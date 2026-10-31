package com.sentinel.sentinel_x.config;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.springframework.http.HttpInputMessage;
import org.springframework.http.HttpOutputMessage;
import org.springframework.http.MediaType;
import org.springframework.http.converter.AbstractHttpMessageConverter;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.converter.HttpMessageConverter;

import java.io.IOException;
import java.util.List;

/**
 * Boot 4 的 Web 层使用 Jackson 3（tools.jackson），但 AI 代理/研究接口仍返回
 * Jackson 2 的 com.fasterxml.jackson.databind.JsonNode。若交给 Jackson 3
 * 默认转换器，会把 JsonNode 当成普通 Bean 输出一堆 isContainerNode 等字段。
 *
 * 这里为 JsonNode 单独注册 Jackson 2 写出转换器，放在默认转换器之前。
 */
@Configuration
public class JacksonNodeWebConfig implements WebMvcConfigurer {

    private final ObjectMapper jackson2ObjectMapper;

    public JacksonNodeWebConfig(ObjectMapper jackson2ObjectMapper) {
        this.jackson2ObjectMapper = jackson2ObjectMapper;
    }

    @Override
    public void extendMessageConverters(List<HttpMessageConverter<?>> converters) {
        converters.add(0, new JsonNodeMessageConverter(jackson2ObjectMapper));
    }

    static final class JsonNodeMessageConverter extends AbstractHttpMessageConverter<JsonNode> {
        private final ObjectMapper mapper;

        JsonNodeMessageConverter(ObjectMapper mapper) {
            super(MediaType.APPLICATION_JSON, new MediaType("application", "*+json"));
            this.mapper = mapper;
        }

        @Override
        public boolean canRead(Class<?> clazz, MediaType mediaType) {
            return false;
        }

        @Override
        protected boolean supports(Class<?> clazz) {
            return JsonNode.class.isAssignableFrom(clazz);
        }

        @Override
        protected JsonNode readInternal(Class<? extends JsonNode> clazz,
                                        HttpInputMessage inputMessage) throws HttpMessageNotReadableException {
            throw new HttpMessageNotReadableException("JsonNode request body is not supported", inputMessage);
        }

        @Override
        protected void writeInternal(JsonNode node, HttpOutputMessage outputMessage) throws IOException {
            mapper.writeValue(outputMessage.getBody(), node);
        }
    }
}
