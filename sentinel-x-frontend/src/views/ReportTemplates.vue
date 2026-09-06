<template>
  <div class="report-templates">
    <el-card shadow="never" class="search-card">
      <div class="header-row">
        <div>
          <h3>报告模板管理</h3>
          <p>自定义扫描报告的 CSS 样式模板，默认模板将用于自动生成的报告</p>
        </div>
        <el-button type="primary" @click="openAddDialog" v-if="canEdit">新增模板</el-button>
      </div>
    </el-card>

    <el-card shadow="never">
      <div class="list-toolbar">
        <el-input
            v-model="searchKeyword"
            placeholder="按模板名称搜索"
            clearable
            style="width: 240px"
            @keyup.enter="() => (listPage = 1)"
        />
        <span class="muted">共 {{ filteredTemplates.length }} 个模板</span>
      </div>
      <el-table v-loading="loading" :data="pagedTemplates" border stripe empty-text="暂无报告模板">
        <el-table-column prop="id" label="ID" width="70" />
        <el-table-column prop="templateName" label="模板名称" min-width="160" show-overflow-tooltip />
        <el-table-column label="默认模板" width="100" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.isDefault === 1" type="success" effect="plain">默认</el-tag>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column prop="createTime" label="创建时间" width="180" />
        <el-table-column prop="updateTime" label="更新时间" width="180" />
        <el-table-column label="操作" width="260" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openEditDialog(row)" v-if="canEdit">编辑</el-button>
            <el-button link type="success" @click="handleSetDefault(row)" v-if="canEdit && row.isDefault !== 1">设为默认</el-button>
            <el-button link type="warning" @click="openPreviewDialog(row)">预览</el-button>
            <el-button link type="danger" @click="handleDelete(row)" v-if="canEdit">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="pagination-wrapper">
        <el-pagination
            background
            layout="total, prev, pager, next, sizes"
            :total="filteredTemplates.length"
            :page-size="listPageSize"
            v-model:current-page="listPage"
            :page-sizes="[10, 20, 50]"
        />
      </div>
    </el-card>

    <!-- 新增/编辑弹窗 -->
    <el-dialog
        v-model="dialogVisible"
        :title="dialogMode === 'add' ? '新增模板' : '编辑模板'"
        width="760px"
        :close-on-click-modal="false"
        @closed="resetForm"
    >
      <el-form ref="formRef" :model="formData" :rules="formRules" label-width="90px">
        <el-form-item label="模板名称" prop="templateName">
          <el-input v-model="formData.templateName" placeholder="例如：深色科技风" maxlength="50" />
        </el-form-item>
        <el-form-item label="CSS 样式" prop="cssStyle">
          <el-input
              v-model="formData.cssStyle"
              type="textarea"
              :rows="14"
              placeholder="输入应用于报告 HTML 的完整 CSS，例如：&#10;body { font-family: 'Microsoft YaHei'; }&#10;h1 { color: #1a73e8; border-bottom: 2px solid #1a73e8; }&#10;table { border-collapse: collapse; width: 100%; }&#10;th, td { border: 1px solid #ddd; padding: 8px; }"
          />
        </el-form-item>
        <el-form-item label="在线预览">
          <div class="live-preview-wrapper">
            <div class="preview-note">编辑 CSS 时右侧实时渲染到示例报告结构（sandbox iframe，无脚本执行）：</div>
            <iframe class="preview-frame live" sandbox :srcdoc="editPreviewDoc" />
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dialogVisible = false">取消</el-button>
        <el-button type="primary" :loading="submitLoading" @click="handleSubmit">确定</el-button>
      </template>
    </el-dialog>

    <!-- 预览弹窗 -->
    <el-dialog v-model="previewVisible" :title="`模板预览 - ${previewTemplate.templateName || ''}`" width="760px">
      <div class="preview-note">
        报告中的动态数据由后端渲染，此处仅预览模板 CSS 对固定示例结构的效果：
      </div>
      <iframe
          class="preview-frame"
          sandbox
          :srcdoc="previewDoc"
      />
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import request from '@/utils/request'
import { useUserStore } from '@/store/user'

const userStore = useUserStore()

const templateList = ref([])
const loading = ref(false)
const canEdit = computed(() => userStore.hasPermission('report:template'))

const dialogVisible = ref(false)
const dialogMode = ref('add')
const submitLoading = ref(false)
const formRef = ref(null)

const formData = reactive({ id: null, templateName: '', cssStyle: '' })
const formRules = {
  templateName: [{ required: true, message: '请输入模板名称', trigger: 'blur' }],
  cssStyle: [{ required: true, message: '请输入 CSS 样式', trigger: 'blur' }]
}

const previewVisible = ref(false)
const previewTemplate = reactive({})

// 列表搜索与前端分页（模板数量少，列表接口不分页，前端过滤即可）
const searchKeyword = ref('')
const listPage = ref(1)
const listPageSize = 10
const filteredTemplates = computed(() => {
  const kw = searchKeyword.value.trim().toLowerCase()
  if (!kw) return templateList.value
  return templateList.value.filter(t => (t.templateName || '').toLowerCase().includes(kw))
})
const pagedTemplates = computed(() => {
  const start = (listPage.value - 1) * listPageSize
  return filteredTemplates.value.slice(start, start + listPageSize)
})

onMounted(fetchTemplateList)

async function fetchTemplateList() {
  loading.value = true
  try {
    const res = await request.get('/report-templates')
    if (res.code === 200) {
      templateList.value = res.data || []
    } else {
      ElMessage.error(res.message || '获取模板列表失败')
    }
  } catch (e) {
    ElMessage.error('网络异常，请稍后重试')
  } finally {
    loading.value = false
  }
}

function openAddDialog() {
  dialogMode.value = 'add'
  resetForm()
  dialogVisible.value = true
}

function openEditDialog(row) {
  dialogMode.value = 'edit'
  Object.assign(formData, { id: row.id, templateName: row.templateName, cssStyle: row.cssStyle })
  dialogVisible.value = true
}

async function handleSubmit() {
  if (!formRef.value) return
  await formRef.value.validate(async (valid) => {
    if (!valid) return
    submitLoading.value = true
    try {
      const payload = { ...formData }
      let res
      if (dialogMode.value === 'add') {
        delete payload.id
        res = await request.post('/report-templates', payload)
      } else {
        res = await request.put('/report-templates', payload)
      }
      if (res.code === 200) {
        ElMessage.success(dialogMode.value === 'add' ? '新增成功' : '修改成功')
        dialogVisible.value = false
        fetchTemplateList()
      } else {
        ElMessage.error(res.message || '操作失败')
      }
    } catch (e) {
      ElMessage.error('提交失败，请检查网络')
    } finally {
      submitLoading.value = false
    }
  })
}

async function handleSetDefault(row) {
  try {
    const res = await request.put(`/report-templates/${row.id}/default`)
    if (res.code === 200) {
      ElMessage.success(`已将「${row.templateName}」设为默认模板`)
      // 即时反馈：本地先更新默认标记，再后台同步一次
      templateList.value = templateList.value.map(t => ({
        ...t,
        isDefault: t.id === row.id ? 1 : 0
      }))
      fetchTemplateList()
    } else {
      ElMessage.error(res.message || '设置失败')
    }
  } catch (e) {
    ElMessage.error('设置请求失败')
  }
}

async function handleDelete(row) {
  try {
    await ElMessageBox.confirm(
        row.isDefault === 1 ? '该模板是默认模板，确定删除吗？' : '确定删除该模板吗？',
        '删除确认', { type: 'warning' }
    )
  } catch {
    return
  }
  try {
    const res = await request.delete(`/report-templates/${row.id}`)
    if (res.code === 200) {
      ElMessage.success('删除成功')
      fetchTemplateList()
    } else {
      ElMessage.error(res.message || '删除失败')
    }
  } catch (e) {
    ElMessage.error('删除请求失败')
  }
}

// 预览：srcdoc + sandbox（无 allow-scripts）隔离执行，模板 CSS 仅作用于示例内容
function openPreviewDialog(row) {
  Object.assign(previewTemplate, row)
  previewVisible.value = true
}

// 编辑弹窗中的实时预览：随 formData.cssStyle 输入即时更新
const editPreviewDoc = computed(() => buildPreviewDoc(formData.cssStyle))

const previewDoc = computed(() => buildPreviewDoc(previewTemplate.cssStyle || ''))

function buildPreviewDoc(css) {
  const html = `
    <h1>扫描报告</h1>
    <p>任务：一键扫描资产 example.com &nbsp;|&nbsp; 生成时间：示例时间</p>
    <h2>漏洞概览</h2>
    <table>
      <thead><tr><th>漏洞名称</th><th>等级</th><th>状态</th></tr></thead>
      <tbody>
        <tr><td>SQL 注入</td><td>高危</td><td>待处理</td></tr>
        <tr><td>存储型 XSS</td><td>中危</td><td>待处理</td></tr>
        <tr><td>信息泄露</td><td>低危</td><td>已修复</td></tr>
      </tbody>
    </table>
    <h2>漏洞详情</h2>
    <p>此处为报告正文示例内容，展示模板 CSS 对标题、表格、正文的效果。</p>
  `
  // 模板 CSS 来自管理员输入，仅在 sandbox iframe 中渲染（无脚本执行）
  return `<!DOCTYPE html><html><head><meta charset="utf-8"><style>${css || ''}</style></head><body>${html}</body></html>`
}

function resetForm() {
  Object.assign(formData, { id: null, templateName: '', cssStyle: '' })
  if (formRef.value) formRef.value.clearValidate()
}
</script>

<style scoped>
.report-templates { padding: 16px; }
.search-card { margin-bottom: 16px; }
.search-card h3 { margin: 0; color: #e2e8f0; }
.search-card p { margin: 6px 0 0; color: #94a3b8; font-size: 13px; }
.header-row { display: flex; justify-content: space-between; align-items: center; }
.muted { color: #94a3b8; }
.preview-note { color: #94a3b8; font-size: 12px; margin-bottom: 8px; }
.preview-frame { width: 100%; height: 420px; border: 1px solid rgba(255, 255, 255, 0.12); border-radius: 8px; background: #fff; }
.preview-frame.live { height: 280px; }
.live-preview-wrapper { width: 100%; }
.list-toolbar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.pagination-wrapper { margin-top: 16px; display: flex; justify-content: flex-end; }
</style>
