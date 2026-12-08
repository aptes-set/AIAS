<template>
  <div class="not-found">
    <div class="nf-card">
      <p class="nf-code">404</p>
      <h1>这条路径没有对应的页面</h1>
      <p class="nf-desc">可能是链接过期、权限变更，或地址拼写有误。</p>
      <div class="nf-actions">
        <el-button type="primary" @click="$router.push('/')">回到概览</el-button>
        <el-button @click="$router.back()">返回上一页</el-button>
      </div>
    </div>
  </div>
</template>

<script setup>
</script>

<style scoped>
.not-found {
  min-height: 100vh;
  display: grid;
  place-items: center;
  padding: 24px;
  background: var(--bg);
}
.nf-card {
  width: min(460px, 100%);
  padding: 44px;
  text-align: center;
  border: 1px solid var(--line);
  border-radius: var(--radius-lg);
  background: var(--surface);
}
.nf-code {
  margin: 0;
  color: var(--blue);
  font-size: 64px;
  font-weight: 700;
  letter-spacing: -0.06em;
}
.nf-card h1 {
  margin: 16px 0 8px;
  color: var(--text);
  font-size: 22px;
  font-weight: 650;
}
.nf-desc {
  margin: 0 0 24px;
  color: var(--text-2);
  font-size: 13px;
}
.nf-actions {
  display: flex;
  justify-content: center;
  gap: 10px;
  flex-wrap: wrap;
}
</style>
