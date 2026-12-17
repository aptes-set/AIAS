<template>
  <div class="authorization-fields" data-test="authorization-fields">
    <div class="authorization-fields__intro">
      <strong>授权信息</strong>
      <span>这些字段会随任务传给 AI，作为授权凭证与范围依据；请填写真实、可核验的信息。</span>
    </div>

    <el-form-item label="授权凭证引用" prop="authorizationRef" data-test="auth-ref-item">
      <el-input
        :model-value="modelValue.authorizationRef"
        placeholder="SRC 工单号 / 授权书编号 / 众测项目 ID；自有靶场可填“自有靶场”"
        maxlength="255"
        data-test="auth-ref-input"
        @update:model-value="set('authorizationRef', $event)"
      />
    </el-form-item>

    <el-form-item label="授权工单 ID（engagementId，可选）" prop="engagementId">
      <el-input
        :model-value="modelValue.engagementId"
        type="number"
        min="1"
        placeholder="已创建的授权工单/交战 ID；没有就留空"
        data-test="auth-engagement-input"
        @update:model-value="set('engagementId', $event)"
      />
    </el-form-item>

    <el-form-item label="允许的目标白名单" prop="allowHosts">
      <el-input
        :model-value="modelValue.allowHosts"
        type="textarea"
        :rows="2"
        placeholder="明确列出允许的域名/主机，逗号或换行分隔，例如：www.example.com, api.example.com（可写显式通配符 *.example.com）"
        data-test="auth-allow-hosts-input"
        @update:model-value="set('allowHosts', $event)"
      />
      <div class="field-help">只列授权范围内的主机；AI 不会把范围描述自行扩大成未列出的子域名。</div>
    </el-form-item>

    <el-form-item label="明确排除的主机/路径（可选）">
      <el-input
        :model-value="modelValue.excludeHosts"
        placeholder="例如：admin.example.com, pay.example.com/api"
        data-test="auth-exclude-hosts-input"
        @update:model-value="set('excludeHosts', $event)"
      />
    </el-form-item>

    <div class="authorization-fields__row">
      <el-form-item label="授权方（可选）">
        <el-input
          :model-value="modelValue.authorizer"
          placeholder="资产所有者 / SRC 项目方"
          data-test="auth-authorizer-input"
          @update:model-value="set('authorizer', $event)"
        />
      </el-form-item>
      <el-form-item label="授权方联系人（可选）">
        <el-input
          :model-value="modelValue.authorizerContact"
          placeholder="联系人/工单负责人（不要填密码）"
          data-test="auth-contact-input"
          @update:model-value="set('authorizerContact', $event)"
        />
      </el-form-item>
    </div>

    <el-form-item label="授权/项目规则链接（可选）">
      <el-input
        :model-value="modelValue.authorizationUrl"
        placeholder="SRC/众测项目页面或授权书链接"
        data-test="auth-url-input"
        @update:model-value="set('authorizationUrl', $event)"
      />
    </el-form-item>

    <div class="authorization-fields__row">
      <el-form-item label="授权时间窗开始（可选）">
        <el-input
          :model-value="modelValue.authorizationWindowStart"
          type="datetime-local"
          data-test="auth-window-start-input"
          @update:model-value="set('authorizationWindowStart', $event)"
        />
      </el-form-item>
      <el-form-item label="授权时间窗结束（可选）">
        <el-input
          :model-value="modelValue.authorizationWindowEnd"
          type="datetime-local"
          data-test="auth-window-end-input"
          @update:model-value="set('authorizationWindowEnd', $event)"
        />
      </el-form-item>
    </div>

    <el-form-item label="授权范围补充说明/项目规则（可选）">
      <el-input
        :model-value="modelValue.authorizationNotes"
        type="textarea"
        :rows="2"
        placeholder="例如：仅允许只读验证；禁止 SQL 注入；具体排除项或 SRC 规则"
        data-test="auth-notes-input"
        @update:model-value="set('authorizationNotes', $event)"
      />
    </el-form-item>
  </div>
</template>

<script setup>
const props = defineProps({
  modelValue: { type: Object, required: true }
})
const emit = defineEmits(['update:modelValue'])

function set(key, value) {
  emit('update:modelValue', { ...props.modelValue, [key]: value })
}
</script>

<style scoped>
.authorization-fields {
  margin: 4px 0 10px;
  padding: 12px 14px 2px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: var(--surface-2);
}

.authorization-fields__intro {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin-bottom: 10px;
  color: var(--text-2);
  font-size: 12px;
  line-height: 1.5;
}

.authorization-fields__intro strong {
  color: var(--text);
  font-size: 13px;
}

.authorization-fields__row {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
}

@media (max-width: 600px) {
  .authorization-fields__row {
    grid-template-columns: 1fr;
  }
}
</style>
