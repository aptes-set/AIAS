package com.sentinel.sentinel_x.controller;

import com.baomidou.mybatisplus.extension.plugins.pagination.Page;
import com.sentinel.sentinel_x.dto.AssetDTO;
import com.sentinel.sentinel_x.entity.Asset;
import com.sentinel.sentinel_x.service.AssetService;
import com.sentinel.sentinel_x.service.UserAccountService;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.http.MediaType;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

import java.util.List;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * AssetController CRUD 主流程单元测试（MockMvc standalone + Mockito）。
 */
class AssetControllerTest {

    private AssetService assetService;
    private UserAccountService userAccountService;
    private MockMvc mockMvc;

    @BeforeEach
    void setUp() {
        assetService = mock(AssetService.class);
        userAccountService = mock(UserAccountService.class);
        when(userAccountService.getUserIdByUsername("admin")).thenReturn(1L);
        AssetController controller = new AssetController(assetService, userAccountService);
        mockMvc = MockMvcBuilders.standaloneSetup(controller)
                .setControllerAdvice(new com.sentinel.sentinel_x.common.GlobalExceptionHandler())
                .build();
        SecurityContextHolder.getContext().setAuthentication(
                new UsernamePasswordAuthenticationToken("admin", "N/A", List.of()));
    }

    @AfterEach
    void tearDown() {
        SecurityContextHolder.clearContext();
    }

    private Asset sampleAsset(Long id) {
        Asset asset = new Asset();
        asset.setId(id);
        asset.setAssetName("官网");
        asset.setTarget("https://example.com");
        asset.setAssetType("URL");
        asset.setUserId(1L);
        asset.setStatus(1);
        return asset;
    }

    @Test
    void listShouldReturnPagedAssets() throws Exception {
        Page<Asset> page = new Page<>(1, 10);
        page.setRecords(List.of(sampleAsset(1L)));
        page.setTotal(1);
        when(assetService.getAssetPage(any(), eq(1L))).thenReturn(page);

        mockMvc.perform(get("/api/assets")
                        .param("pageNum", "1").param("pageSize", "10"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data.total").value(1))
                .andExpect(jsonPath("$.data.records[0].target").value("https://example.com"));
    }

    @Test
    void addShouldDelegateToService() throws Exception {
        mockMvc.perform(post("/api/assets")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"assetName":"官网","target":"https://example.com","assetType":"URL","status":1}
                                """))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data").value("新增成功"));

        ArgumentCaptor<AssetDTO> captor = ArgumentCaptor.forClass(AssetDTO.class);
        verify(assetService).addAsset(captor.capture(), eq(1L));
        assertThat(captor.getValue().getTarget()).isEqualTo("https://example.com");
    }

    @Test
    void updateShouldDelegateToService() throws Exception {
        mockMvc.perform(put("/api/assets")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"id":1,"assetName":"官网-改","target":"https://example.com","assetType":"URL","status":0}
                                """))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200));

        verify(assetService).updateAsset(any(AssetDTO.class), eq(1L));
    }

    @Test
    void deleteShouldDelegateToService() throws Exception {
        mockMvc.perform(delete("/api/assets/1"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200));

        verify(assetService).deleteAsset(eq(1L), eq(1L));
    }

    @Test
    void batchDeleteShouldReturnDeletedCount() throws Exception {
        when(assetService.deleteAssets(List.of(1L, 2L), 1L)).thenReturn(2);

        mockMvc.perform(delete("/api/assets/batch")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("[1,2]"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data").value(2));

        verify(assetService).deleteAssets(eq(List.of(1L, 2L)), eq(1L));
    }

    @Test
    void batchGroupShouldReturnUpdatedCount() throws Exception {
        when(assetService.batchUpdateGroup(eq(List.of(1L, 2L)), eq(3L), eq(1L))).thenReturn(2);

        mockMvc.perform(put("/api/assets/batch-group")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"assetIds\":[1,2],\"groupId\":3}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.code").value(200))
                .andExpect(jsonPath("$.data").value(2));

        verify(assetService).batchUpdateGroup(eq(List.of(1L, 2L)), eq(3L), eq(1L));
    }
}
