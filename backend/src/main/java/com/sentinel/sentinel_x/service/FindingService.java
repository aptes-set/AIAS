package com.sentinel.sentinel_x.service;

import com.sentinel.sentinel_x.dto.FindingCreateDTO;
import com.sentinel.sentinel_x.dto.FindingPatchDTO;
import com.sentinel.sentinel_x.dto.FindingTransitionDTO;
import com.sentinel.sentinel_x.entity.Finding;

import java.util.List;

public interface FindingService {

    Finding create(Long taskId, Long userId, FindingCreateDTO dto);

    Finding get(Long taskId, Long id);

    Finding getByFingerprint(Long taskId, String fingerprint);

    List<Finding> list(Long taskId, String severity, String status, String vulnType);

    Finding patch(Long taskId, Long id, FindingPatchDTO dto);

    Finding transition(Long taskId, Long id, FindingTransitionDTO dto);
}