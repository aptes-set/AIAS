<template>
  <div class="structured-result">
    <!-- 存活探测 -->
    <template v-if="scanType === 'alive_detect'">
      <el-descriptions :column="1" border>
        <el-descriptions-item label="目标">{{ result?.target || '-' }}</el-descriptions-item>
        <el-descriptions-item label="存活状态">
          <el-tag :type="result?.alive ? 'success' : 'danger'">{{ result?.alive ? '存活' : '不存活' }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="开放端口">
          <el-tag v-for="port in result?.open_ports || []" :key="port" size="small" style="margin-right: 4px">{{ port }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="详情">{{ result?.detail || '无' }}</el-descriptions-item>
      </el-descriptions>
    </template>

    <!-- HTTP安全头检测 -->
    <template v-else-if="scanType === 'http_header'">
      <div v-if="result?.error" class="error-text">检测失败：{{ result.error }}</div>
      <template v-else>
        <h5>缺失的安全头</h5>
        <el-table :data="result?.missing_headers || []" border stripe size="small">
          <el-table-column prop="header" label="Header" min-width="200" />
          <el-table-column prop="description" label="描述" min-width="250" />
        </el-table>
        <h5 class="sub-title">已存在的安全头</h5>
        <el-table :data="result?.present_headers || []" border stripe size="small">
          <el-table-column prop="header" label="Header" min-width="200" />
          <el-table-column prop="value" label="值" min-width="250" show-overflow-tooltip />
        </el-table>
        <p>安全评分：{{ result?.score }} / {{ result?.total }}</p>
      </template>
    </template>

    <!-- 敏感文件探测 -->
    <template v-else-if="scanType === 'sensitive_file'">
      <el-table :data="result?.found_files || []" border stripe size="small" empty-text="未发现敏感文件">
        <el-table-column prop="path" label="路径" min-width="200" />
        <el-table-column prop="url" label="URL" min-width="250" show-overflow-tooltip />
        <el-table-column prop="size" label="大小(字节)" width="120" />
      </el-table>
      <p>共测试 {{ result?.total_tested || 0 }} 个路径</p>
    </template>

    <!-- 接口路由探测 -->
    <template v-else-if="scanType === 'api_route'">
      <el-table :data="routeTable" border stripe size="small" empty-text="未发现API接口">
        <el-table-column prop="index" label="#" width="60" />
        <el-table-column prop="route" label="接口路径" min-width="250" />
      </el-table>
      <p>共发现 {{ result?.total_found || 0 }} 个接口</p>
    </template>

    <!-- 配置风险核查 -->
    <template v-else-if="scanType === 'config_check'">
      <el-table :data="result?.findings || []" border stripe size="small" empty-text="未发现配置风险">
        <el-table-column prop="path" label="路径" min-width="180" />
        <el-table-column prop="detail" label="风险描述" min-width="200" />
        <el-table-column prop="status" label="状态码" width="100" />
      </el-table>
      <p>共测试 {{ result?.total_tested || 0 }} 项</p>
    </template>

    <!-- 服务版本识别 -->
    <template v-else-if="scanType === 'service_version'">
      <el-table :data="result?.services || []" border stripe size="small">
        <el-table-column prop="port" label="端口" width="100" />
        <el-table-column prop="service" label="服务" width="150" />
        <el-table-column prop="version" label="版本/Banner" min-width="250" show-overflow-tooltip />
      </el-table>
    </template>

    <!-- OS指纹探测 -->
    <template v-else-if="scanType === 'os_fingerprint'">
      <el-descriptions :column="1" border>
        <el-descriptions-item label="目标">{{ result?.target || '-' }}</el-descriptions-item>
        <el-descriptions-item label="开放端口">
          <el-tag v-for="port in result?.open_ports || []" :key="port" size="small" style="margin-right: 4px">{{ port }}</el-tag>
        </el-descriptions-item>
        <el-descriptions-item label="猜测操作系统">{{ result?.os_guess || '未知' }}</el-descriptions-item>
        <el-descriptions-item label="详情">{{ result?.detail || '-' }}</el-descriptions-item>
      </el-descriptions>
    </template>

    <!-- Cookie安全审计 -->
    <template v-else-if="scanType === 'cookie_audit'">
      <el-table :data="result?.issues || []" border stripe size="small" empty-text="Cookie安全配置良好">
        <el-table-column prop="cookie" label="Cookie名称" min-width="150" />
        <el-table-column prop="issue" label="问题" min-width="200" />
        <el-table-column prop="risk" label="风险" min-width="200" />
      </el-table>
    </template>

    <!-- 其他未明确类型：兜底显示 JSON（防止遗漏） -->
    <template v-else>
      <pre class="json-pre">{{ JSON.stringify(result, null, 2) }}</pre>
    </template>
  </div>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  scanType: { type: String, required: true },
  resultJson: { type: Object, default: () => ({}) }
})

const result = computed(() => props.resultJson)

const routeTable = computed(() => {
  const routes = props.resultJson?.found_routes || []
  return routes.map((route, index) => ({ index: index + 1, route }))
})
</script>

<style scoped>
.structured-result {
  padding: 8px 0;
}
.sub-title {
  margin-top: 16px;
}
.error-text {
  color: #f87171;
  margin-bottom: 12px;
}
.json-pre {
  background: rgba(0, 0, 0, 0.3);
  padding: 10px;
  border-radius: 4px;
  white-space: pre-wrap;
  word-break: break-all;
  font-size: 12px;
}
</style>