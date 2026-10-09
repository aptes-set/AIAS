<template>
  <div class="scan-task">
    <!-- 顶部工具栏 -->
    <el-card shadow="never" class="toolbar-card">
      <div class="toolbar">
        <div class="left">
          <span class="toolbar-label">自动生成报告：</span>
          <el-switch v-model="globalAutoReport" />
          <el-button type="success" :disabled="selectedTasks.length === 0" @click="batchGenerateReports">
            批量生成报告（已选 {{ selectedTasks.length }} 个）
          </el-button>
          <el-button type="danger" :disabled="selectedTasks.length === 0" @click="batchDeleteTasks">
            批量删除（已选 {{ selectedTasks.length }} 个）
          </el-button>
        </div>
        <div class="right">
          <el-select v-model="queryForm.status" placeholder="状态筛选" clearable style="width: 140px" @change="handleSearch">
            <el-option label="执行中" value="RUNNING" />
            <el-option label="已完成" value="FINISHED" />
            <el-option label="失败" value="FAILED" />
            <el-option label="已停止" value="STOPPED" />
          </el-select>
          <el-input v-model="queryForm.keyword" placeholder="任务名/目标搜索" clearable style="width: 200px" @keyup.enter="handleSearch" />
          <el-button type="primary" @click="handleSearch">搜索</el-button>
        </div>
      </div>
    </el-card>

    <!-- 创建任务卡片 -->
    <el-card shadow="never" class="create-card">
      <template #header>
        <span>创建扫描任务</span>
      </template>
      <el-form :model="createForm" :rules="createRules" ref="createFormRef" label-width="100px">
        <el-row :gutter="16">
          <el-col :span="8">
            <el-form-item label="任务名称" prop="taskName">
              <el-input v-model="createForm.taskName" placeholder="留空则自动生成" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="扫描类型" prop="scanType">
              <el-select v-model="createForm.scanType" style="width: 100%" @change="handleScanTypeChange">
                <el-option label="一键扫描资产" value="auto_scan_asset" />
                <el-option label="端口扫描" value="port_scan" />
                <el-option label="子域名扫描" value="subdomain_scan" />
                <el-option label="Web指纹识别" value="web_fingerprint" />
                <el-option label="目录扫描" value="dir_scan" />
                <el-option label="SQL注入检测" value="sql_injection" />
                <el-option label="XSS检测" value="xss" />
                <el-option label="未授权访问检测" value="unauthorized_access" />
                <el-option label="存活探测" value="alive_detect" />
                <el-option label="HTTP安全头检测" value="http_header" />
                <el-option label="敏感文件探测" value="sensitive_file" />
                <el-option label="弱口令检测" value="weak_password" />
                <el-option label="接口路由探测" value="api_route" />
                <el-option label="配置风险核查" value="config_check" />
                <el-option label="服务版本识别" value="service_version" />
                <el-option label="OS指纹探测" value="os_fingerprint" />
                <el-option label="Cookie安全审计" value="cookie_audit" />
                <el-option label="命令执行检测" value="command_execution" />
                <el-option label="文件包含检测" value="file_inclusion" />
                <el-option label="路径穿越检测" value="path_traversal" />
                <el-option label="SSRF检测" value="ssrf" />
                <el-option label="信息泄露检测" value="info_leak" />
                <el-option label="授权渗透测试" value="authorized_pentest" />
              </el-select>
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="目标" prop="target">
              <el-input v-model="createForm.target" :placeholder="targetPlaceholder" />
            </el-form-item>
          </el-col>
        </el-row>

        <!-- 端口扫描专属字段 -->
        <el-row v-if="createForm.scanType === 'port_scan' || createForm.scanType === 'auto_scan_asset'" :gutter="16">
          <el-col :span="8">
            <el-form-item label="端口范围" prop="ports">
              <el-input v-model="createForm.ports" placeholder="例如：80,443,3000-3010（留空扫常见端口）" />
            </el-form-item>
          </el-col>
          <el-col :span="4">
            <el-button @click="createForm.ports = 'common'">一键常用</el-button>
          </el-col>
          <el-col :span="8">
            <el-form-item label="超时(秒)">
              <el-input-number v-model="createForm.timeout" :min="0.1" :max="10" :step="0.1" />
            </el-form-item>
          </el-col>
        </el-row>

        <!-- 目录扫描专属字段 -->
        <el-row v-if="createForm.scanType === 'dir_scan'" :gutter="16">
          <el-col :span="8">
            <el-form-item label="字典文件">
              <el-input v-model="createForm.dict" placeholder="默认 dir_dict.txt" />
            </el-form-item>
          </el-col>
          <el-col :span="8">
            <el-form-item label="并发数">
              <el-input-number v-model="createForm.maxConcurrency" :min="1" :max="1000" :step="10" />
            </el-form-item>
          </el-col>
        </el-row>

        <!-- 授权渗透测试专属字段（仅在获得书面授权的目标上使用） -->
        <template v-if="createForm.scanType === 'authorized_pentest'">
          <el-row :gutter="16">
            <el-col :span="8">
              <el-form-item label="会话模式">
                <el-radio-group v-model="createForm.pentestMode">
                  <el-radio label="manual">凭证直填</el-radio>
                  <el-radio label="auto">自动登录</el-radio>
                </el-radio-group>
              </el-form-item>
            </el-col>
            <el-col :span="8">
              <el-form-item label="垂直越权探测">
                <el-switch v-model="createForm.enableVerticalCheck" active-text="开启" inactive-text="关闭" />
                <div class="form-tip">使用当前凭证尝试访问 /admin/* 等管理接口</div>
              </el-form-item>
            </el-col>
            <el-col :span="16" v-if="createForm.pentestMode === 'manual'">
              <el-form-item label="Token / Cookie">
                <el-input v-model="createForm.token" placeholder="Bearer Token（优先）" style="margin-bottom: 6px" show-password />
                <el-input v-model="createForm.cookie" placeholder="Cookie 字符串，如 k1=v1; k2=v2" show-password />
              </el-form-item>
            </el-col>
          </el-row>
          <el-row :gutter="16" v-if="createForm.pentestMode === 'auto'">
            <el-col :span="8">
              <el-form-item label="登录URL" prop="loginUrl">
                <el-input v-model="createForm.loginUrl" placeholder="如 /login" />
              </el-form-item>
            </el-col>
            <el-col :span="8">
              <el-form-item label="用户名/密码">
                <el-input v-model="createForm.username" placeholder="用户名" style="margin-bottom: 6px" />
                <el-input v-model="createForm.password" placeholder="密码" type="password" show-password />
              </el-form-item>
            </el-col>
            <el-col :span="8">
              <el-form-item label="表单字段名">
                <el-input v-model="createForm.usernameField" placeholder="用户名字段，默认 username" style="margin-bottom: 6px" />
                <el-input v-model="createForm.passwordField" placeholder="密码字段，默认 password" />
              </el-form-item>
            </el-col>
          </el-row>
          <!-- AI 五维一体分析开关（模块六：扫描任务自动运行五维分析，默认全部开启） -->
          <el-row :gutter="16">
            <el-col :span="24">
              <el-form-item label="AI 分析">
                <div class="ai-switch-group">
                  <div class="ai-switch-item">
                    <el-switch v-model="createForm.enableDevMindset" />
                    <span>开发者思维分析</span>
                  </div>
                  <div class="ai-switch-item">
                    <el-switch v-model="createForm.enableAiDataflow" />
                    <span>数据流捕获与黑盒测试</span>
                  </div>
                  <div class="ai-switch-item">
                    <el-switch v-model="createForm.enablePsychologyProfile" />
                    <span>心理学画像</span>
                  </div>
                  <div class="ai-switch-item">
                    <el-switch v-model="createForm.enableAssessAuthz" />
                    <span>授权研判</span>
                  </div>
                  <div class="ai-switch-item">
                    <el-switch v-model="createForm.enableFuseEvidence" />
                    <span>证据融合</span>
                  </div>
                </div>
                <!-- 商业化：AI 模型选择 + 预计积分消耗 -->
                <div class="ai-switch-item" style="margin-top: 8px">
                  <el-select v-model="createForm.aiModel" size="small" style="width: 230px"
                             placeholder="AI 模型（默认）" clearable>
                    <el-option v-for="m in aiModelOptions" :key="m.model" :value="m.model"
                               :label="`${m.displayName}（${m.price}/千token）`" />
                  </el-select>
                  <span class="form-tip" style="margin-left: 8px">
                    预计消耗约 {{ aiCostEstimate }} 积分/次（实际按真实 token 计量扣费，余额见用户中心）
                  </span>
                </div>
                <div class="form-tip">扫描任务将自动执行勾选的 AI 分析，结果写入漏洞详情对应标签页，人工可补充修正</div>
              </el-form-item>
            </el-col>
          </el-row>
        </template>

        <el-row>
          <el-col :span="8" class="create-btn-col">
            <el-button type="primary" :loading="creating" @click="handleCreate">开始扫描</el-button>
          </el-col>
        </el-row>
      </el-form>
    </el-card>

    <!-- 任务列表 -->
    <el-card shadow="never" class="list-card">
      <template #header>
        <span>任务列表</span>
      </template>

      <el-table
          ref="taskTableRef"
          v-loading="loading"
          :data="taskList"
          border
          stripe
          :row-class-name="taskRowClass"
          @selection-change="handleSelectionChange"
          empty-text="暂无扫描任务"
      >
        <el-table-column type="selection" width="55" :selectable="checkSelectable" />
        <el-table-column prop="id" label="ID" width="80" />
        <el-table-column prop="taskName" label="任务名称" min-width="160" show-overflow-tooltip />
        <el-table-column prop="target" label="目标" min-width="140" show-overflow-tooltip />
        <el-table-column prop="scanType" label="类型" width="120">
          <template #default="{ row }">
            {{ scanTypeText(row.scanType) }}
          </template>
        </el-table-column>
        <el-table-column prop="status" label="状态" width="100">
          <template #default="{ row }">
            <el-tag :type="statusTagType(row.status)">{{ statusText(row.status) }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="进度" width="130">
          <template #default="{ row }">
            <el-progress :percentage="getDisplayProgress(row)" :status="row.status === 'FAILED' ? 'exception' : undefined" />
          </template>
        </el-table-column>
        <el-table-column prop="createTime" label="创建时间" width="180" />
        <el-table-column label="操作" width="240" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row)">详情</el-button>
            <el-button link type="success" @click="generateReport(row.id)">生成报告</el-button>
            <el-button v-if="['RUNNING','WAITING'].includes(row.status)" link type="warning" @click="handleStopTask(row)">停止</el-button>
            <el-button link type="danger" @click="handleDeleteTask(row)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>

      <div class="pagination-wrapper">
        <el-pagination
            background
            layout="total, prev, pager, next, sizes"
            :total="total"
            v-model:current-page="queryForm.pageNum"
            v-model:page-size="queryForm.pageSize"
            :page-sizes="[10, 20, 50, 100]"
            @size-change="fetchTaskList"
            @current-change="fetchTaskList"
        />
      </div>
    </el-card>

    <!-- 任务详情抽屉 -->
    <el-drawer v-model="detailDrawer" title="任务详情" size="900px">
      <div v-loading="detailLoading" class="detail-content">
        <template v-if="currentTask">
          <el-descriptions :column="2" border>
            <el-descriptions-item label="任务ID">{{ currentTask.id }}</el-descriptions-item>
            <el-descriptions-item label="任务名称">{{ currentTask.taskName }}</el-descriptions-item>
            <el-descriptions-item label="目标">{{ currentTask.target }}</el-descriptions-item>
            <el-descriptions-item label="类型">{{ scanTypeText(currentTask.scanType) }}</el-descriptions-item>
            <el-descriptions-item label="状态">
              <el-tag :type="statusTagType(currentTask.status)">{{ statusText(currentTask.status) }}</el-tag>
            </el-descriptions-item>
            <el-descriptions-item label="进度">
              <el-progress :percentage="getDisplayProgress(currentTask)" :status="currentTask.status === 'FAILED' ? 'exception' : undefined" />
            </el-descriptions-item>
            <el-descriptions-item label="创建时间">{{ currentTask.createTime }}</el-descriptions-item>
            <el-descriptions-item label="错误信息">{{ currentTask.errorMsg || '无' }}</el-descriptions-item>
          </el-descriptions>

          <!-- 根据扫描类型渲染不同结果 -->
          <div class="result-container">
            <!-- 端口扫描 -->
            <div v-if="currentTask.scanType === 'port_scan'" class="result-section">
              <h4>端口扫描结果</h4>
              <el-table :data="portResults" border stripe size="small">
                <el-table-column prop="port" label="端口" width="100" />
                <el-table-column prop="service" label="服务" width="150" />
                <el-table-column prop="banner" label="Banner" min-width="200" show-overflow-tooltip />
              </el-table>
              <p v-if="portResults.length === 0" class="empty-tip">未发现开放端口</p>
              <p class="total-scanned">共扫描 {{ totalScanned }} 个端口</p>
            </div>

            <!-- 子域名扫描 -->
            <div v-if="currentTask.scanType === 'subdomain_scan'" class="result-section">
              <h4>子域名扫描结果</h4>
              <el-table :data="subdomainResults" border stripe size="small">
                <el-table-column prop="domain" label="子域名" min-width="250" />
                <el-table-column prop="ip" label="IP 地址" width="150" />
                <el-table-column label="来源" width="200">
                  <template #default="{ row }">
                    <el-tag v-for="src in row.sources" :key="src" size="small" type="info">{{ src }}</el-tag>
                  </template>
                </el-table-column>
              </el-table>
              <p v-if="subdomainResults.length === 0" class="empty-tip">未发现子域名</p>
              <p class="total-scanned">共测试 {{ totalScanned }} 条记录</p>
            </div>

            <!-- Web指纹识别 -->
            <div v-if="currentTask.scanType === 'web_fingerprint'" class="result-section">
              <h4>Web指纹识别结果</h4>
              <el-descriptions :column="2" border>
                <el-descriptions-item label="CMS">{{ fingerprintResult?.cms || '未识别' }}</el-descriptions-item>
                <el-descriptions-item label="框架">{{ fingerprintResult?.framework || '未识别' }}</el-descriptions-item>
                <el-descriptions-item label="服务器">{{ fingerprintResult?.server || '未识别' }}</el-descriptions-item>
                <el-descriptions-item label="CDN">{{ fingerprintResult?.cdn || '未识别' }}</el-descriptions-item>
                <el-descriptions-item label="语言">{{ fingerprintResult?.language || '未识别' }}</el-descriptions-item>
                <el-descriptions-item label="标题">{{ fingerprintResult?.title || '无' }}</el-descriptions-item>
              </el-descriptions>
              <div v-if="fingerprintResult?.all_matches && fingerprintResult.all_matches.length > 0" class="sub-section">
                <h5>匹配详情</h5>
                <el-table :data="fingerprintResult.all_matches" border stripe size="small">
                  <el-table-column prop="name" label="名称" min-width="150" />
                  <el-table-column prop="category" label="类别" width="120" />
                  <el-table-column prop="confidence" label="置信度" width="100">
                    <template #default="{ row }">{{ (row.confidence * 100).toFixed(1) }}%</template>
                  </el-table-column>
                </el-table>
              </div>
            </div>

            <!-- 目录扫描 -->
            <div v-if="currentTask.scanType === 'dir_scan'" class="result-section">
              <h4>目录扫描结果</h4>
              <el-table :data="dirResults" border stripe size="small">
                <el-table-column prop="path" label="路径" min-width="200" />
                <el-table-column prop="status_code" label="状态码" width="100" />
                <el-table-column prop="content_length" label="内容长度" width="100" />
                <el-table-column prop="title" label="标题" min-width="150" show-overflow-tooltip />
                <el-table-column prop="category" label="分类" width="120" />
              </el-table>
              <p v-if="dirResults.length === 0" class="empty-tip">未发现目录或路径</p>
              <p class="total-scanned">共测试 {{ totalScanned }} 个路径</p>
            </div>

            <!-- 漏洞类扫描（SQL注入、XSS等） -->
            <div v-if="isVulnScanType(currentTask.scanType)" class="result-section">
              <h4>漏洞检测结果</h4>
              <div v-if="vulnResult && vulnResult.confidence > 0">
                <el-descriptions :column="1" border>
                  <el-descriptions-item label="漏洞名称">{{ vulnResult.vuln_name }}</el-descriptions-item>
                  <el-descriptions-item label="目标">{{ vulnResult.target }}</el-descriptions-item>
                  <el-descriptions-item label="等级">{{ vulnResult.level }}</el-descriptions-item>
                  <el-descriptions-item label="置信度">{{ Math.round(vulnResult.confidence * 100) }}%</el-descriptions-item>
                  <el-descriptions-item label="证据链">
                    <el-collapse v-if="vulnEvidenceItems.length > 0" class="evidence-collapse">
                      <el-collapse-item :title="`证据链（${vulnEvidenceItems.length} 条）`">
                        <div v-for="(item, idx) in vulnEvidenceItems" :key="idx" class="evidence-item">
                          <span v-if="item.label" class="evidence-label">{{ item.label }}：</span>
                          <pre class="evidence-pre">{{ item.content }}</pre>
                        </div>
                      </el-collapse-item>
                    </el-collapse>
                    <span v-else>无</span>
                  </el-descriptions-item>
                </el-descriptions>
              </div>
              <el-empty v-else description="未发现漏洞" />
            </div>

            <!-- 一键扫描资产 -->
            <div v-if="currentTask.scanType === 'auto_scan_asset' && autoScanResult" class="result-section">
              <h4>一键扫描资产结果</h4>
              <!-- 子域名列表 -->
              <div v-if="autoScanResult.subdomains && autoScanResult.subdomains.length > 0" class="sub-section">
                <h5>发现的子域名 ({{ autoScanResult.subdomains.length }})</h5>
                <el-table :data="autoScanResult.subdomains" border stripe size="small">
                  <el-table-column prop="domain" label="子域名" min-width="200" />
                  <el-table-column prop="ip" label="IP" width="150" />
                  <el-table-column label="来源" width="200">
                    <template #default="{ row }">
                      <el-tag v-for="src in row.sources" :key="src" size="small" type="info">{{ src }}</el-tag>
                    </template>
                  </el-table-column>
                </el-table>
              </div>
              <el-empty v-else description="未发现子域名" :image-size="60" />

              <!-- 资产列表（包含端口、指纹、漏洞） -->
              <div v-if="autoScanResult.assets && autoScanResult.assets.length > 0" class="sub-section">
                <h5>资产详情 ({{ autoScanResult.assets.length }})</h5>
                <el-collapse>
                  <el-collapse-item v-for="asset in autoScanResult.assets" :key="asset.target" :title="asset.target">
                    <!-- 开放端口 -->
                    <div v-if="asset.open_ports && asset.open_ports.length > 0">
                      <h6>开放端口</h6>
                      <el-table :data="asset.open_ports" border stripe size="small">
                        <el-table-column prop="port" label="端口" width="100" />
                        <el-table-column prop="service" label="服务" width="150" />
                        <el-table-column prop="banner" label="Banner" min-width="200" show-overflow-tooltip />
                      </el-table>
                    </div>
                    <div v-else>无开放端口</div>
                    <!-- 指纹 -->
                    <div v-if="asset.fingerprint && Object.keys(asset.fingerprint).length > 0">
                      <h6>指纹</h6>
                      <p>CMS: {{ asset.fingerprint.cms || '未识别' }} | 框架: {{ asset.fingerprint.framework || '未识别' }} | 服务器: {{ asset.fingerprint.server || '未识别' }} | 语言: {{ asset.fingerprint.language || '未识别' }}</p>
                    </div>
                    <!-- 漏洞 -->
                    <div v-if="asset.vulns && asset.vulns.length > 0">
                      <h6>漏洞</h6>
                      <el-table :data="asset.vulns" border stripe size="small">
                        <el-table-column type="expand">
                          <template #default="{ row }">
                            <div v-if="evidenceChainItems(row.evidence).length > 0" class="expand-evidence">
                              <h6>证据链</h6>
                              <div v-for="(item, idx) in evidenceChainItems(row.evidence)" :key="idx" class="evidence-item">
                                <span v-if="item.label" class="evidence-label">{{ item.label }}：</span>
                                <pre class="evidence-pre">{{ item.content }}</pre>
                              </div>
                            </div>
                            <div v-else class="expand-evidence">暂无证据链数据</div>
                          </template>
                        </el-table-column>
                        <el-table-column prop="vuln_name" label="名称" min-width="150" />
                        <el-table-column prop="level" label="等级" width="100" />
                        <el-table-column prop="confidence" label="置信度" width="100">
                          <template #default="{ row }">{{ Math.round(row.confidence * 100) }}%</template>
                        </el-table-column>
                      </el-table>
                    </div>
                    <div v-else>未发现漏洞</div>
                  </el-collapse-item>
                </el-collapse>
              </div>

              <!-- 证据图谱（表格化） -->
              <div v-if="autoScanResult.evidence_graph && autoScanResult.evidence_graph.length > 0" class="sub-section">
                <h5>证据图谱 ({{ autoScanResult.evidence_graph.length }})</h5>
                <el-table :data="autoScanResult.evidence_graph" border stripe size="small">
                  <el-table-column prop="type" label="类型" width="100" />
                  <el-table-column prop="target" label="目标" min-width="150" />
                  <el-table-column label="数据" min-width="300">
                    <template #default="{ row }">
                      <pre class="evidence-pre">{{ formatEvidence(row.data) }}</pre>
                    </template>
                  </el-table-column>
                </el-table>
              </div>
            </div>

            <!-- 其他类型：结构化显示，不再原始JSON -->
            <div v-else-if="shouldShowStructured(currentTask.scanType)" class="result-section">
              <h4>{{ scanTypeText(currentTask.scanType) }}结果</h4>
              <structured-result :scan-type="currentTask.scanType" :result-json="genericResult" />
            </div>
          </div>
        </template>
      </div>
    </el-drawer>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, onBeforeUnmount, watch, defineAsyncComponent } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '@/utils/request'

// 异步加载结构化结果组件，减少主包体积（需另建组件文件，此处略）
const StructuredResult = defineAsyncComponent(() => import('./StructuredResult.vue'))

const route = useRoute()

const GLOBAL_AUTO_REPORT_KEY = 'sentinel_auto_report'
const globalAutoReport = ref(localStorage.getItem(GLOBAL_AUTO_REPORT_KEY) === 'true')
watch(globalAutoReport, (newVal) => {
  localStorage.setItem(GLOBAL_AUTO_REPORT_KEY, String(newVal))
})

const createFormRef = ref(null)
const creating = ref(false)
const createForm = reactive({
  taskName: '',
  target: '',
  scanType: 'auto_scan_asset',
  ports: 'common',
  timeout: 1,
  dict: 'dir_dict.txt',
  maxConcurrency: 500,
  // 授权渗透测试（非 AI 基础能力）
  pentestMode: 'manual',
  token: '',
  cookie: '',
  loginUrl: '',
  username: '',
  password: '',
  usernameField: 'username',
  passwordField: 'password',
  // 是否探测垂直越权（普通用户访问管理接口）
  enableVerticalCheck: true,
  // AI 五维一体分析开关（默认全部开启，与引擎 enable_* 开关一一对应）
  enableDevMindset: true,
  enableAiDataflow: true,
  enablePsychologyProfile: true,
  enableAssessAuthz: true,
  enableFuseEvidence: true,
  // 商业化：本任务 AI 分析使用的模型（空 = 平台默认模型）
  aiModel: ''
})

// ===== 商业化：AI 模型目录与积分预估 =====
const aiModelOptions = ref([])
const AI_ESTIMATED_TOKENS = 2000 // 经验估算：单次五维分析约 2 千 token
const aiCostEstimate = computed(() => {
  const m = aiModelOptions.value.find(x => x.model === createForm.aiModel)
  const price = Number(m?.price || 0)
  return Math.max(0, Math.round(price * (AI_ESTIMATED_TOKENS / 1000) * 100) / 100)
})

async function fetchAiModels() {
  try {
    const res = await request.get('/ai/models')
    if (res.code === 200 && res.data) {
      aiModelOptions.value = (res.data.models || [])
        .filter(m => m.status === 'enabled')
        .map(m => ({ model: m.model, displayName: m.displayName || m.model, price: m.price }))
    }
  } catch (e) { /* 模型目录拉取失败不阻塞创建任务 */ }
}
onMounted(fetchAiModels)

const targetPlaceholder = computed(() => {
  switch (createForm.scanType) {
    case 'auto_scan_asset': return '域名或IP，如 example.com'
    case 'port_scan': return 'IP或域名，如 192.168.1.1'
    case 'subdomain_scan': return '根域名，如 example.com'
    case 'web_fingerprint':
    case 'dir_scan':
    case 'sql_injection':
    case 'xss':
    case 'sensitive_file':
    case 'api_route':
    case 'config_check':
    case 'cookie_audit':
    case 'command_execution':
    case 'file_inclusion':
    case 'path_traversal':
    case 'ssrf':
    case 'info_leak':
    case 'authorized_pentest':
      return 'URL，如 http://example.com'
    default: return ''
  }
})

const createRules = {
  taskName: [{ max: 200, message: '任务名称不能超过200个字符', trigger: 'blur' }],
  target: [{ required: true, message: '请输入目标', trigger: 'blur' }],
  scanType: [{ required: true, message: '请选择扫描类型', trigger: 'change' }],
  ports: [
    {
      validator: (rule, value, callback) => {
        if (createForm.scanType === 'port_scan') {
          if (!value) callback(new Error('端口范围不能为空'))
          else if (!/^(common|web|db|all|\d+(-\d+)?(,\s*\d+(-\d+)?)*)$/.test(value)) callback(new Error('端口格式如 22,80,443 或 1-1000，或填 common'))
          else callback()
        } else callback()
      },
      trigger: 'blur'
    }
  ]
}

const loading = ref(false)
const taskList = ref([])
const total = ref(0)
const queryForm = reactive({ pageNum: 1, pageSize: 10, status: '', keyword: '' })
const taskTableRef = ref(null)
const selectedTasks = ref([])
// 新建任务高亮：15 秒内列表中高亮显示
const highlightTaskId = ref(null)
let highlightTimer = null

function taskRowClass({ row }) {
  return row.id === highlightTaskId.value ? 'task-row-highlight' : ''
}

const detailDrawer = ref(false)
const detailLoading = ref(false)
const currentTask = ref(null)
const portResults = ref([])
const subdomainResults = ref([])
const fingerprintResult = ref(null)
const dirResults = ref([])
const vulnResult = ref(null)
const genericResult = ref(null)
const autoScanResult = ref(null)
const totalScanned = ref(0)
let pollingTimer = null
let listPollTimer = null

onMounted(() => {
  if (route.query.target) createForm.target = route.query.target
  fetchTaskList()
  startListPolling()
})

onBeforeUnmount(() => {
  stopPolling()
  stopListPolling()
})

function handleScanTypeChange() {
  if (createForm.scanType === 'port_scan' || createForm.scanType === 'auto_scan_asset') createForm.ports = ''
  if (createForm.scanType === 'dir_scan') createForm.dict = 'dir_dict.txt'
}

function extractRootDomain(input) {
  let domain = input.trim().replace(/^https?:\/\//i, '')
  domain = domain.split('/')[0]
  domain = domain.split(':')[0]
  domain = domain.replace(/^www\./i, '')
  domain = domain.replace(/\.+$/, '')
  return domain
}

async function handleCreate() {
  if (!createFormRef.value) return
  await createFormRef.value.validate(async (valid) => {
    if (!valid) return
    creating.value = true
    try {
      const finalTaskName = createForm.taskName.trim() || generateDefaultTaskName()
      let finalTarget = createForm.target.trim()
      if (createForm.scanType === 'auto_scan_asset') {
        finalTarget = extractRootDomain(finalTarget)
      }

      let options = {}
      if (createForm.scanType === 'port_scan') {
        options = { ports: createForm.ports, timeout: createForm.timeout }
      } else if (createForm.scanType === 'subdomain_scan') {
        options = { dict: 'subdomain_dict.txt', timeout: createForm.timeout, max_concurrency: 1000 }
      } else if (createForm.scanType === 'web_fingerprint') {
        options = { timeout: createForm.timeout }
      } else if (createForm.scanType === 'dir_scan') {
        options = { dict: createForm.dict, max_concurrency: createForm.maxConcurrency }
      } else if (createForm.scanType === 'auto_scan_asset') {
        options = { timeout: createForm.timeout }
        if (createForm.ports && createForm.ports.trim()) {
          options.ports = createForm.ports.trim()
        }
      } else if (createForm.scanType === 'authorized_pentest') {
        // 授权渗透：凭证走 options 透传给引擎（双模式）
        options = { timeout: createForm.timeout, mode: createForm.pentestMode,
                    enable_vertical_check: createForm.enableVerticalCheck,
                    // AI 五维一体分析开关（引擎默认开启，此处显式下发用户选择）
                    enable_dev_mindset: createForm.enableDevMindset,
                    enable_ai_dataflow: createForm.enableAiDataflow,
                    enable_psychology_profile: createForm.enablePsychologyProfile,
                    enable_assess_authz: createForm.enableAssessAuthz,
                    enable_fuse_evidence: createForm.enableFuseEvidence }
        if (createForm.pentestMode === 'manual') {
          if (createForm.token) options.token = createForm.token
          if (createForm.cookie) options.cookie = createForm.cookie
        } else {
          options.login_url = createForm.loginUrl
          options.username = createForm.username
          options.password = createForm.password
          options.username_field = createForm.usernameField || 'username'
          options.password_field = createForm.passwordField || 'password'
        }
      } else {
        options = { timeout: createForm.timeout }
      }

      const data = {
        taskName: finalTaskName,
        target: finalTarget,
        scanType: createForm.scanType,
        autoReport: globalAutoReport.value,
        options
      }

      const res = await request.post('/scan-tasks', data)
      if (res.code === 200) {
        ElMessage.success('任务创建成功，已定位到任务列表')
        const newTaskId = res.data
        // 回到第一页并高亮新任务；列表轮询会自动刷新 RUNNING 任务进度
        queryForm.pageNum = 1
        queryForm.status = ''
        queryForm.keyword = ''
        highlightTaskId.value = newTaskId
        fetchTaskList().then(() => {
          startListPolling()
          // 高亮 15 秒后自动取消
          if (highlightTimer) clearTimeout(highlightTimer)
          highlightTimer = setTimeout(() => { highlightTaskId.value = null }, 15000)
        })
        createForm.taskName = ''
        createForm.target = ''
        createForm.ports = 'common'
        createForm.timeout = 1
        createForm.dict = 'dir_dict.txt'
        createForm.maxConcurrency = 500
      } else {
        ElMessage.error(res.message || '创建失败')
      }
    } catch (e) {
      ElMessage.error('请求失败，请稍后重试')
    } finally {
      creating.value = false
    }
  })
}

function generateDefaultTaskName() {
  const typeLabels = {
    auto_scan_asset: '一键扫描资产', port_scan: '端口扫描', subdomain_scan: '子域名扫描',
    web_fingerprint: 'Web指纹识别', dir_scan: '目录扫描', sql_injection: 'SQL注入检测',
    xss: 'XSS检测', unauthorized_access: '未授权访问检测', alive_detect: '存活探测',
    http_header: 'HTTP安全头检测', sensitive_file: '敏感文件探测', weak_password: '弱口令检测',
    api_route: '接口路由探测', config_check: '配置风险核查', service_version: '服务版本识别',
    os_fingerprint: 'OS指纹探测', cookie_audit: 'Cookie安全审计', command_execution: '命令执行检测',
    file_inclusion: '文件包含检测', path_traversal: '路径穿越检测', ssrf: 'SSRF检测', info_leak: '信息泄露检测'
  }
  const label = typeLabels[createForm.scanType] || '扫描任务'
  const timestamp = new Date().toISOString().replace(/[-:T]/g, '').slice(0, 14)
  return `${label}-${createForm.target}-${timestamp}`
}

async function fetchTaskList(silent = false) {
  if (!silent) loading.value = true
  try {
    const params = {
      pageNum: queryForm.pageNum,
      pageSize: queryForm.pageSize,
      status: queryForm.status || undefined,
      keyword: queryForm.keyword || undefined
    }
    const res = await request.get('/scan-tasks', { params })
    if (res.code === 200) {
      taskList.value = res.data.records || []
      total.value = Number(res.data.total) || 0  // 后端 Long 统一序列化为字符串，分页需转数值
    } else if (!silent) {
      ElMessage.error(res.message || '获取任务列表失败')
    }
  } catch (e) {
    if (!silent) ElMessage.error('网络异常，请稍后重试')
  } finally {
    if (!silent) loading.value = false
  }
}

function handleSearch() { queryForm.pageNum = 1; fetchTaskList() }

// 列表轮询：存在执行中的任务时每 3 秒静默刷新，进度条与状态实时更新；
// 页面不可见时暂停轮询，避免后台标签页持续请求
function startListPolling() {
  if (listPollTimer) return
  listPollTimer = setInterval(() => {
    if (document.visibilityState === 'hidden') return
    if (taskList.value.some(t => t.status === 'RUNNING' || t.status === 'WAITING')) {
      fetchTaskList(true)
    }
  }, 3000)
}

function stopListPolling() {
  if (listPollTimer) { clearInterval(listPollTimer); listPollTimer = null }
}

function handleSelectionChange(selection) { selectedTasks.value = selection }
function checkSelectable(row) { return row.status !== 'RUNNING' }

async function batchGenerateReports() {
  const finishedTasks = selectedTasks.value.filter(task => task.status === 'FINISHED')
  if (finishedTasks.length === 0) { ElMessage.warning('请至少选择一个已完成的任务'); return }
  let successCount = 0, failCount = 0
  const failReasons = []
  for (const task of finishedTasks) {
    try {
      const res = await request.post(`/reports/generate/${task.id}`)
      if (res.code === 200) successCount++
      else { failCount++; failReasons.push(`任务${task.id}: ${res.message}`) }
    } catch (e) { failCount++; failReasons.push(`任务${task.id}: 网络异常`) }
  }
  if (failCount === 0) ElMessage.success(`成功生成 ${successCount} 份报告`)
  else ElMessage.warning(`成功 ${successCount} 份，失败 ${failCount} 份。${failReasons.join('；')}`)
  selectedTasks.value = []
}

async function batchDeleteTasks() {
  if (selectedTasks.value.length === 0) return
  try {
    await ElMessageBox.confirm(`确定删除选中的 ${selectedTasks.value.length} 个任务吗？`, '批量删除确认', { type: 'warning' })
  } catch { return }
  let successCount = 0, failCount = 0
  const failReasons = []
  for (const task of selectedTasks.value) {
    try {
      const res = await request.delete(`/scan-tasks/${task.id}`)
      if (res.code === 200) successCount++
      else { failCount++; failReasons.push(`任务${task.id}: ${res.message}`) }
    } catch (e) { failCount++; failReasons.push(`任务${task.id}: 网络异常`) }
  }
  if (failCount === 0) ElMessage.success(`成功删除 ${successCount} 个任务`)
  else ElMessage.warning(`成功 ${successCount} 个，失败 ${failCount} 个。${failReasons.join('；')}`)
  selectedTasks.value = []
  fetchTaskList()
}

async function generateReport(taskId) {
  try {
    const res = await request.post(`/reports/generate/${taskId}`)
    if (res.code === 200) ElMessage.success('报告生成成功')
    else ElMessage.error(res.message || '生成失败')
  } catch (e) { ElMessage.error('请求失败，请稍后重试') }
}

async function handleStopTask(row) {
  try {
    await ElMessageBox.confirm(`确定停止任务 "${row.taskName}" 吗？`, '停止确认', { type: 'warning' })
  } catch { return }
  try {
    const res = await request.post(`/scan-tasks/${row.id}/stop`)
    if (res.code === 200) {
      ElMessage.success('任务停止指令已发送')
      fetchTaskList()
    } else {
      ElMessage.error(res.message || '停止失败')
    }
  } catch (e) {
    ElMessage.error('请求失败，请稍后重试')
  }
}

async function handleDeleteTask(row) {
  try { await ElMessageBox.confirm(`确定删除任务 ${row.taskName} 吗？`, '删除确认', { type: 'warning' }) } catch { return }
  try {
    const res = await request.delete(`/scan-tasks/${row.id}`)
    if (res.code === 200) { ElMessage.success('删除成功'); fetchTaskList() }
    else ElMessage.error(res.message || '删除失败')
  } catch (e) { ElMessage.error('删除请求失败') }
}

// 进度条显示引擎实时上报的真实进度；未收到进度消息前给一个初始值避免显示 0% 卡住
function getDisplayProgress(task) {
  if (!task) return 0
  if (task.status === 'RUNNING') return task.progress || 2
  return task.progress || 0
}

async function openDetail(row) {
  stopPolling()
  detailDrawer.value = true
  await fetchDetail(row.id, false)
  if (currentTask.value && ['RUNNING', 'WAITING'].includes(currentTask.value.status)) {
    pollingTimer = setInterval(() => fetchDetail(row.id, true), 3000)
  }
}

async function fetchDetail(taskId, silent = true) {
  if (!silent) detailLoading.value = true
  try {
    const res = await request.get(`/scan-tasks/${taskId}`)
    if (res.code === 200) {
      currentTask.value = res.data
      portResults.value = []
      subdomainResults.value = []
      fingerprintResult.value = null
      dirResults.value = []
      vulnResult.value = null
      genericResult.value = null
      autoScanResult.value = null
      totalScanned.value = 0
      if (res.data.resultJson) {
        try {
          const result = JSON.parse(res.data.resultJson)
          if (currentTask.value.scanType === 'port_scan') {
            portResults.value = result.open_ports || []
            totalScanned.value = result.total_scanned || 0
          } else if (currentTask.value.scanType === 'subdomain_scan') {
            subdomainResults.value = result.subdomains || []
            totalScanned.value = result.total_tested || 0
          } else if (currentTask.value.scanType === 'web_fingerprint') {
            fingerprintResult.value = result
          } else if (currentTask.value.scanType === 'dir_scan') {
            dirResults.value = result.found_paths || []
            totalScanned.value = result.total_tested || 0
          } else if (currentTask.value.scanType === 'auto_scan_asset') {
            autoScanResult.value = result
          } else if (isVulnScanType(currentTask.value.scanType)) {
            vulnResult.value = result
          } else {
            genericResult.value = result
          }
        } catch (e) { console.error('resultJson 解析失败', e) }
      }
      if (['FINISHED','FAILED','STOPPED'].includes(res.data.status)) {
        stopPolling()
      }
    } else if (!silent) {
      ElMessage.error(res.message || '获取详情失败')
    }
  } catch (e) { if (!silent) ElMessage.error('请求失败，请稍后重试') }
  finally { if (!silent) detailLoading.value = false }
}

function stopPolling() { if (pollingTimer) { clearInterval(pollingTimer); pollingTimer = null } }

function scanTypeText(type) {
  const map = {
    auto_scan_asset: '一键扫描资产', port_scan: '端口扫描', subdomain_scan: '子域名扫描',
    web_fingerprint: 'Web指纹识别', dir_scan: '目录扫描', sql_injection: 'SQL注入检测',
    xss: 'XSS检测', unauthorized_access: '未授权访问检测', alive_detect: '存活探测',
    http_header: 'HTTP安全头检测', sensitive_file: '敏感文件探测', weak_password: '弱口令检测',
    api_route: '接口路由探测', config_check: '配置风险核查', service_version: '服务版本识别',
    os_fingerprint: 'OS指纹探测', cookie_audit: 'Cookie安全审计', command_execution: '命令执行检测',
    file_inclusion: '文件包含检测', path_traversal: '路径穿越检测', ssrf: 'SSRF检测', info_leak: '信息泄露检测',
    authorized_pentest: '授权渗透测试'
  }
  return map[type] || type
}

function isVulnScanType(type) {
  return ['sql_injection','xss','unauthorized_access','command_execution','file_inclusion','path_traversal','ssrf','info_leak','weak_password','authorized_pentest'].includes(type)
}

function shouldShowStructured(type) {
  return !['port_scan','subdomain_scan','web_fingerprint','dir_scan','auto_scan_asset','sql_injection','xss','unauthorized_access','command_execution','file_inclusion','path_traversal','ssrf','info_leak','weak_password','authorized_pentest'].includes(type)
}

function formatEvidence(evidence) {
  if (!evidence || typeof evidence !== 'object') return String(evidence ?? '')
  return Object.entries(evidence).map(([k,v]) => {
    if (typeof v === 'object') return `${k}: ${JSON.stringify(v)}`
    return `${k}: ${v}`
  }).join('\n')
}

const vulnEvidenceItems = computed(() => evidenceChainItems(vulnResult.value?.evidence))

function evidenceChainItems(evidence) {
  if (evidence == null || evidence === '') return []
  if (Array.isArray(evidence)) {
    return evidence.map((item, idx) => {
      if (item && typeof item === 'object') {
        return { label: item.step ?? item.name ?? item.title ?? `#${idx + 1}`, content: formatEvidence(item) }
      }
      return { label: `#${idx + 1}`, content: String(item) }
    })
  }
  if (typeof evidence === 'object') {
    return Object.entries(evidence).map(([k, v]) => ({
      label: k,
      content: typeof v === 'object' ? JSON.stringify(v, null, 2) : String(v)
    }))
  }
  return [{ label: '', content: String(evidence) }]
}

function evidenceGraphType(type) {
  const map = { port: 'primary', fingerprint: 'success', vuln: 'danger' }
  return map[type] || 'info'
}

function statusText(status) {
  const map = { WAITING:'等待中', RUNNING:'执行中', FINISHED:'已完成', FAILED:'失败', STOPPED:'已停止' }
  return map[status] || status
}
function statusTagType(status) {
  const map = { WAITING:'info', RUNNING:'primary', FINISHED:'success', FAILED:'danger', STOPPED:'info' }
  return map[status] || 'info'
}
</script>

<style scoped>
.scan-task { padding: 16px; }
.form-tip { font-size: 12px; color: #94a3b8; line-height: 1.4; margin-top: 2px; }
.ai-switch-group { display: flex; flex-wrap: wrap; gap: 10px 24px; width: 100%; }
.ai-switch-item { display: flex; align-items: center; gap: 6px; font-size: 13px; color: #e2e8f0; }
:deep(.task-row-highlight) { background: rgba(103, 194, 58, 0.12); }
.toolbar-card { margin-bottom: 16px; }
.toolbar { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 10px; }
.left, .right { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.toolbar-label { font-size: 14px; color: #333; }
.create-card { margin-bottom: 16px; }
.list-card { margin-bottom: 16px; }
.create-btn-col { display: flex; align-items: center; justify-content: flex-end; }
.pagination-wrapper { margin-top: 16px; display: flex; justify-content: flex-end; }
.detail-content { padding: 0 16px; }
.result-container { margin-top: 20px; }
.result-section, .sub-section { margin-top: 20px; }
.sub-section h5, .sub-section h6 { margin-bottom: 10px; }
.total-scanned { margin-top: 12px; color: #94a3b8; font-size: 14px; }
.evidence-pre { margin: 0; white-space: pre-wrap; word-break: break-all; font-size: 12px; max-height: 300px; overflow: auto; }
.evidence-collapse { width: 100%; }
.evidence-item { margin-bottom: 8px; }
.evidence-label { font-size: 13px; color: #94a3b8; font-weight: 500; }
.expand-evidence { padding: 4px 16px; }
.empty-tip { color: #64748b; text-align: center; padding: 20px; }
</style>