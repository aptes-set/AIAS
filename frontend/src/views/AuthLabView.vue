<template>
  <section>
    <header class="page-head">
      <div class="page-head__main">
        <p class="page-kicker">工作区</p>
        <h1 class="page-title">登录适配器</h1>
        <p class="page-sub">按站点 Adapter 展示字段，人工填写。字段不写死。</p>
      </div>
    </header>

    <div class="auth-layout">
      <section class="surface surface-pad">
        <h2 class="section-title">Adapter</h2>
        <div class="adapter-list">
          <button v-for="item in adapters" :key="item.id" type="button" class="adapter-row"
                  :class="{ 'is-active': adapterId === item.id }" @click="choose(item)">
            <span><strong>{{ item.label }}</strong><span class="small">{{ item.id }} · {{ item.login_url }}</span></span>
            <span class="small">{{ item.fields?.length || 0 }} 字段</span>
          </button>
        </div>
      </section>

      <section v-if="challenge" class="surface surface-pad">
        <div class="section-head">
          <div>
            <h2 class="section-title">{{ challenge.label }}</h2>
            <p class="section-sub">登录页：{{ challenge.login_url }}</p>
          </div>
          <el-button size="small" :loading="loading" @click="loadChallenge">刷新</el-button>
        </div>

        <div class="auth-form">
          <div v-for="field in challenge.fields" :key="field.key" class="auth-field">
            <label>{{ field.label }} <span class="small">{{ field.label_orig }}</span></label>
            <el-select v-if="field.type === 'select'" v-model="values[field.key]" style="width: 100%">
              <el-option v-for="option in field.options || []" :key="option" :label="option" :value="option" />
            </el-select>
            <el-checkbox v-else-if="field.type === 'checkbox'" v-model="values[field.key]">{{ field.label }}</el-checkbox>
            <div v-else-if="field.type === 'captcha'" class="auth-captcha">
              <img v-if="challenge.captcha?.image" :src="`data:image/png;base64,${challenge.captcha.image}`" alt="验证码" />
              <el-input v-model="values[field.key]" placeholder="输入图片验证码" />
            </div>
            <el-input v-else-if="field.type === 'sms_code'"
                      v-model="values[field.key]" placeholder="验证码">
              <template #append>
                <el-button :disabled="cooldown > 0" @click="sendCode">
                  {{ cooldown > 0 ? `${cooldown}s` : '发送验证码' }}
                </el-button>
              </template>
            </el-input>
            <el-input v-else v-model="values[field.key]" :type="field.type === 'password' ? 'password' : 'text'"
                      :show-password="field.type === 'password'" :placeholder="field.label" />
          </div>
          <el-button type="primary" class="auth-submit" :loading="submitting" @click="submit">提交登录</el-button>
          <p v-if="result" class="small">{{ result }}</p>
        </div>
      </section>
    </div>
  </section>
</template>

<script setup>
import { onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { createAuthChallenge, listAuthAdapters, sendAuthCode, submitAuth } from '@/api/auth'

const adapters = ref([])
const adapterId = ref('')
const challenge = ref(null)
const values = reactive({})
const loading = ref(false)
const submitting = ref(false)
const result = ref('')
const cooldown = ref(0)
let timer = null

async function load() {
  try {
    const res = await listAuthAdapters()
    adapters.value = Array.isArray(res.data) ? res.data : []
    if (!adapterId.value && adapters.value.length) await choose(adapters.value[0])
  } catch (e) {
    ElMessage.error(e?.message || 'Adapter 加载失败')
  }
}

async function choose(item) {
  adapterId.value = item.id
  challenge.value = null
  Object.keys(values).forEach((key) => delete values[key])
  await loadChallenge()
}

async function loadChallenge() {
  if (!adapterId.value) return
  loading.value = true
  try {
    const res = await createAuthChallenge(adapterId.value)
    challenge.value = res.data
    for (const field of challenge.value?.fields || []) {
      if (!(field.key in values)) values[field.key] = field.type === 'checkbox' ? false : ''
    }
  } catch (e) {
    ElMessage.error(e?.message || 'Challenge 加载失败')
  } finally {
    loading.value = false
  }
}

async function sendCode() {
  if (cooldown.value > 0) return
  try {
    await sendAuthCode(adapterId.value, { ...values, captcha: { id: challenge.value?.captcha?.id } })
    cooldown.value = Number(challenge.value?.send_code?.cooldown_seconds || 30)
    timer = window.setInterval(() => {
      cooldown.value -= 1
      if (cooldown.value <= 0) { window.clearInterval(timer); timer = null }
    }, 1000)
  } catch (e) {
    ElMessage.error(e?.message || '发送失败')
  }
}

async function submit() {
  submitting.value = true
  result.value = ''
  try {
    const payload = {
      ...values,
      captcha: { id: challenge.value?.captcha?.id }
    }
    const res = await submitAuth(adapterId.value, payload)
    result.value = res.data?.ok ? '登录成功' : `登录失败：${JSON.stringify(res.data?.body || {}).slice(0, 300)}`
    if (res.data?.ok) ElMessage.success('登录成功')
  } catch (e) {
    result.value = e?.message || '登录失败'
    ElMessage.error(result.value)
  } finally {
    submitting.value = false
  }
}

onMounted(load)
onBeforeUnmount(() => { if (timer) window.clearInterval(timer) })
</script>

<style scoped>
.auth-layout { display: grid; grid-template-columns: minmax(0, 0.8fr) minmax(0, 1.2fr); gap: 16px; align-items: start; }
.adapter-list { margin-top: 14px; }
.adapter-row { display: flex; justify-content: space-between; width: 100%; padding: 11px 6px; border: 0; border-top: 1px solid var(--line); background: transparent; color: var(--text); text-align: left; font: inherit; cursor: pointer; }
.adapter-row span:first-child { display: flex; flex-direction: column; gap: 2px; }
.adapter-row:hover, .adapter-row.is-active { background: var(--fill); }
.auth-form { display: flex; flex-direction: column; gap: 12px; margin-top: 16px; }
.auth-field { display: flex; flex-direction: column; gap: 5px; }
.auth-field label { color: var(--text-2); font-size: 12px; font-weight: 550; }
.auth-captcha { display: flex; align-items: center; gap: 10px; }
.auth-captcha img { width: 120px; height: 40px; border: 1px solid var(--line); border-radius: 5px; }
.auth-submit { height: 40px; margin-top: 4px; }
@media (max-width: 900px) { .auth-layout { grid-template-columns: 1fr; } }
</style>
