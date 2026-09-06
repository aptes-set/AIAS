package com.sentinel.sentinel_x.mapper;

import com.baomidou.mybatisplus.core.mapper.BaseMapper;
import com.sentinel.sentinel_x.entity.Permission;
import org.apache.ibatis.annotations.Mapper;
import org.apache.ibatis.annotations.Select;
import java.util.List;

@Mapper
public interface PermissionMapper extends BaseMapper<Permission> {

    @Select("SELECT p.* FROM permission p INNER JOIN role_permission rp ON p.id = rp.permission_id " +
            "INNER JOIN user_role ur ON rp.role_id = ur.role_id WHERE ur.user_id = #{userId}")
    List<Permission> selectPermissionsByUserId(Long userId);
}