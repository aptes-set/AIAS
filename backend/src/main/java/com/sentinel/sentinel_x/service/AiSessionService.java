package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.AiSessionDTO;
import com.sentinel.sentinel_x.entity.AiSession;
import java.util.List;
import java.util.Map;

public interface AiSessionService {
    AiSession create(AiSessionDTO dto, Long userId);
    AiSession update(String sessionId, Long userId, AiSessionDTO dto);
    AiSession getBySessionId(String sessionId, Long userId);
    List<AiSession> listByUser(Long userId);
    void delete(String sessionId, Long userId);
    AiSession verify(String sessionId, Long userId);
    Map<String, Object> getDecryptedForCall(String sessionId, Long userId);
}
