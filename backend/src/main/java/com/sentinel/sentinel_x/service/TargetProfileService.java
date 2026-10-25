package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.TargetProfileDTO;
import com.sentinel.sentinel_x.entity.TargetProfile;

import java.util.List;

public interface TargetProfileService {

    /** 按 taskId upsert（首次 insert，后续 update 且 version+1） */
    TargetProfile upsert(Long taskId, Long userId, TargetProfileDTO dto);

    /** 按 taskId + userId 查（无权返回 null） */
    TargetProfile getByTaskId(Long taskId, Long userId);

    /** 当前用户全部画像（按 update_time desc） */
    List<TargetProfile> listByUser(Long userId);
}