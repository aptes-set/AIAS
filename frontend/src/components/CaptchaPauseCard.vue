<template>
  <div class="captcha-pause-card">
    <div class="card-head">
      <span class="badge">任务暂停</span>
      <span class="reason">{{ reasonText }}</span>
    </div>
    <div class="card-body">
      <p class="hint">{{ data.resumeHint || '需要人工处理后继续' }}</p>
      <div v-if="data.pausePayload?.captchaUrl" class="captcha-image-wrap">
        <img :src="data.pausePayload.captchaUrl" alt="captcha" class="captcha-image" />
      </div>
      <el-input
        v-model="code"
        :placeholder="inputPlaceholder"
        size="large"
        :disabled="submitting"
        @keyup.enter="submit"
      />
      <div class="countdown" v-if="remaining > 0">
        剩余 <b>{{ remaining }}</b> 秒
      </div>
    </div>
    <div class="card-actions">
      <el-button type="primary" :loading="submitting" :disabled="!code.trim()" @click="submit">
        提交并继续
      </el-button>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'

const props = defineProps({
  data: { type: Object, required: true },
  submitting: { type: Boolean, default: false },
})
const emit = defineEmits(['submit'])

const code = ref('')
const remaining = ref(0)
let timer = null

const reasonText = computed(() => ({
  captcha: '验证码',
  high_risk: '高风险操作',
  extra_account: '需要额外账号',
}[props.data.pauseReason] || props.data.pauseReason || '待人工处理'))

const inputPlaceholder = computed(() =>
  props.data.pauseReason === 'captcha' ? '请输入验证码' : '请输入恢复所需的输入')

function tick() {
  if (!props.data.timeoutAt) return
  const left = Math.max(0, Math.floor(props.data.timeoutAt - Date.now() / 1000))
  remaining.value = left
}

onMounted(() => {
  tick()
  timer = setInterval(tick, 1000)
})
onUnmounted(() => { if (timer) clearInterval(timer) })

watch(() => props.data.timeoutAt, tick)

function submit() {
  const v = code.value.trim()
  if (!v) return
  emit('submit', { resumeType: 'captcha', payload: { captchaCode: v } })
  code.value = ''
}
</script>

<style scoped>
.captcha-pause-card {
  border: 1px solid #e6a23c;
  border-radius: 10px;
  background: #fdf6ec;
  padding: 16px 20px;
  margin: 12px 0;
}
.card-head { display: flex; align-items: center; gap: 10px; margin-bottom: 12px; }
.badge { background: #e6a23c; color: #fff; padding: 2px 8px; border-radius: 4px; font-size: 12px; }
.reason { font-weight: 600; color: #b88230; }
.card-body { display: flex; flex-direction: column; gap: 10px; }
.hint { margin: 0; color: #606266; }
.captcha-image-wrap { text-align: center; }
.captcha-image { max-width: 240px; border-radius: 4px; border: 1px solid #dcdfe6; }
.countdown { color: #909399; font-size: 12px; text-align: right; }
.card-actions { margin-top: 12px; text-align: right; }
</style>
