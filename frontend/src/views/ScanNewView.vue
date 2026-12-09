<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <button type="button" class="back-link" @click="$router.push('/scans')">
          <el-icon><ArrowLeft /></el-icon> 扫描任务
        </button>
        <h1 class="page-title">新建扫描</h1>
        <p class="page-sub">填写授权目标，选一类扫描插件。任务创建后由在线引擎执行，进度在详情页刷新。</p>
      </div>
    </header>

    <section class="surface surface-pad form-card">
      <el-form ref="formRef" :model="form" :rules="rules" label-position="top" data-test="scan-form">
        <el-form-item label="任务名称" prop="taskName">
          <el-input v-model="form.taskName" placeholder="例如：生产门户 HTTP 安全头核查" maxlength="120" />
          <div class="field-help">名称用于列表和报告标题。</div>
        </el-form-item>

        <el-form-item label="目标" prop="target">
          <el-input v-model="form.target" :placeholder="targetPlaceholder" />
          <div class="field-help">{{ targetHelp }}</div>
        </el-form-item>

        <el-form-item label="扫描类型" prop="scanType">
          <el-select v-model="form.scanType" placeholder="选择扫描类型" style="width: 100%" data-test="scan-type">
            <el-option-group v-for="group in SCAN_TYPE_GROUPS" :key="group.label" :label="group.label">
              <el-option v-for="item in group.types" :key="item.value" :label="item.label" :value="item.value" />
            </el-option-group>
          </el-select>
          <div v-if="optionHint" class="field-help mono">options 可用键：{{ optionHint }}</div>
        </el-form-item>

        <template v-if="isPortBased">
          <el-form-item :label="form.scanType === 'auto_scan_asset' ? '端口范围（资产扫描）' : '端口范围'">
            <div class="port-row">
              <el-select v-model="form.portPreset" style="width: 160px" data-test="port-preset">
                <el-option label="常用端口" value="common" />
                <el-option label="Web 端口" value="web" />
                <el-option label="数据库端口" value="db" />
                <el-option label="全部端口" value="all" />
                <el-option label="自定义" value="custom" />
              </el-select>
              <el-input
                v-if="form.portPreset === 'custom'"
                v-model="form.ports"
                class="mono-input"
                placeholder="例如 1-1024,3306,6379"
                data-test="port-range"
              />
            </div>
            <div class="field-help">
              常用/Web/数据库/全部走引擎内置端口集；自定义支持逗号与区间（1-1024,3306）。
            </div>
          </el-form-item>

          <el-form-item v-if="form.scanType === 'port_scan'" label="协议与识别">
            <div class="port-row">
              <el-select v-model="form.protocol" style="width: 140px" data-test="port-protocol">
                <el-option label="TCP" value="tcp" />
                <el-option label="UDP" value="udp" />
              </el-select>
              <el-switch v-model="form.identifyServices" active-text="识别服务版本" />
            </div>
          </el-form-item>
        </template>

        <el-form-item label="选项（JSON，可选）">
          <el-input
            v-model="form.options"
            type="textarea"
            :rows="4"
            class="mono-input"
            placeholder='{"timeout": 10, "max_concurrency": 100}'
          />
          <div class="field-help">留空表示使用插件默认值；必须是 JSON 对象。</div>
        </el-form-item>

        <el-form-item label="自动报告">
          <el-switch v-model="form.autoReport" active-text="完成后自动生成报告" inactive-text="手动生成" />
        </el-form-item>

        <div v-if="error" class="inline-error" data-test="scan-new-error">{{ error }}</div>

        <div class="form-actions">
          <el-button type="primary" :loading="submitting" data-test="submit-scan" @click="submit">开始扫描</el-button>
          <el-button @click="$router.push('/scans')">取消</el-button>
        </div>
      </el-form>
    </section>
  </section>
</template>

<script setup>
import { computed, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowLeft } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { SCAN_TYPE_GROUPS, createScanTask } from '@/api/scan'

const router = useRouter()
const formRef = ref(null)
const submitting = ref(false)
const error = ref('')

const form = reactive({
  taskName: '',
  target: '',
  scanType: 'http_header',
  options: '',
  autoReport: true,
  portPreset: 'common',
  ports: '',
  protocol: 'tcp',
  identifyServices: true
})

const rules = {
  taskName: [{ required: true, message: '请输入任务名称', trigger: 'blur' }],
  target: [{ required: true, message: '请输入扫描目标', trigger: 'blur' }],
  scanType: [{ required: true, message: '请选择扫描类型', trigger: 'change' }]
}

const OPTION_HINTS = {
  auto_scan_asset: 'ports(common/web/db/all/1-1024,3306), timeout, max_concurrency',
  port_scan: 'ports, scan_protocol(tcp/udp), timeout, max_concurrency, identify_services, detect_host',
  subdomain_scan: 'dict, timeout, max_concurrency, enable_passive',
  dir_scan: 'dict, max_depth, max_concurrency, timeout',
  web_crawler: 'max_depth, max_urls, concurrency, timeout, respect_robots',
  alive_detect: 'ports, timeout',
  service_version: 'ports, timeout',
  os_fingerprint: 'ports, timeout',
  weak_password: 'services, username_dict, password_dict, timeout',
  file_inclusion: 'params, payloads_file, timeout',
  path_traversal: 'params, depth, timeout',
  command_execution: 'params, timeout',
  authorized_pentest: 'ports, timeout, max_concurrency'
}

const isPortBased = computed(() => ['port_scan', 'auto_scan_asset'].includes(form.scanType))
const optionHint = computed(() => OPTION_HINTS[form.scanType] || '')
const targetPlaceholder = computed(() =>
  ['subdomain_scan'].includes(form.scanType) ? 'example.com' : 'https://example.com 或 10.0.0.10'
)
const targetHelp = computed(() =>
  form.scanType === 'subdomain_scan'
    ? '只填根域名，前后端会自动去掉协议和路径。'
    : '填 URL 或 IP；只填写你有权测试的目标。'
)

function parseOptions() {
  const raw = form.options.trim()
  if (!raw) return {}
  const parsed = JSON.parse(raw)
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
    throw new Error('选项必须是 JSON 对象')
  }
  return parsed
}

async function submit() {
  const valid = await formRef.value?.validate().catch(() => false)
  if (!valid) return

  let options
  try {
    options = parseOptions()
  } catch (e) {
    error.value = e?.message || '选项 JSON 解析失败'
    return
  }

  if (isPortBased.value) {
    const ports = form.portPreset === 'custom' ? form.ports.trim() : form.portPreset
    if (ports) options.ports = ports
    if (form.scanType === 'port_scan') {
      options.scan_protocol = form.protocol
      options.identify_services = form.identifyServices
    }
  }

  error.value = ''
  submitting.value = true
  try {
    const res = await createScanTask({
      taskName: form.taskName.trim(),
      target: form.target.trim(),
      scanType: form.scanType,
      options,
      autoReport: form.autoReport
    })
    const taskId = res?.data
    ElMessage.success('扫描任务已创建')
    if (taskId) router.push(`/scans/${taskId}`)
    else router.push('/scans')
  } catch (e) {
    error.value = e?.message || '扫描任务创建失败'
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.back-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 8px;
  padding: 0;
  border: 0;
  background: transparent;
  color: var(--text-2);
  font: inherit;
  font-size: 12px;
  cursor: pointer;
}
.form-card { max-width: 720px; }
.port-row { display: flex; gap: 10px; align-items: center; width: 100%; }
.field-help { margin-top: 5px; color: var(--text-3); font-size: 11.5px; }
.mono-input :deep(.el-textarea__inner) { font-family: var(--mono); font-size: 12px; }
.form-actions { display: flex; gap: 8px; margin-top: 6px; }
.inline-error {
  padding: 10px 12px;
  margin-bottom: 12px;
  border: 1px solid rgba(215, 0, 21, 0.18);
  border-radius: 8px;
  background: rgba(215, 0, 21, 0.05);
  color: var(--red);
  font-size: 12.5px;
}
</style>
