<template>
  <div class="not-found">
    <div class="nf-orb nf-orb--a" />
    <div class="nf-orb nf-orb--b" />
    <div class="nf-card">
      <p class="nf-code">404</p>
      <h1>这条路径没有对应的页面</h1>
      <p class="nf-desc">可能是链接过期、权限变更，或地址拼写有误。</p>
      <div class="nf-actions">
        <el-button type="primary" @click="$router.push('/dashboard')">回到总览</el-button>
        <el-button text @click="$router.back()">返回上一页</el-button>
      </div>
    </div>
  </div>
</template>

<script setup>
</script>

<style scoped>
.not-found { position: relative; min-height: 100vh; display: grid; place-items: center; background: #0a0f18; overflow: hidden; }
.nf-orb { position: absolute; width: 520px; height: 520px; border-radius: 50%; filter: blur(90px); opacity: .35; }
.nf-orb--a { background: #4f8cf7; top: -180px; left: -120px; }
.nf-orb--b { background: #22d3ee; bottom: -220px; right: -140px; opacity: .22; }
.nf-card { position: relative; text-align: center; padding: 48px 56px; border-radius: 20px; border: 1px solid rgba(148,163,184,.16); background: rgba(15,22,35,.78); backdrop-filter: blur(14px); box-shadow: 0 24px 60px -30px rgba(2,6,23,.9); }
.nf-code { margin: 0; font-size: 76px; font-weight: 800; letter-spacing: .08em; background: linear-gradient(120deg, #93b8ff, #22d3ee); -webkit-background-clip: text; background-clip: text; color: transparent; }
.nf-card h1 { margin: 6px 0 8px; color: #e7edf7; font-size: 22px; }
.nf-desc { margin: 0 0 22px; color: #9aa8bd; font-size: 13.5px; }
.nf-actions { display: flex; gap: 10px; justify-content: center; }
</style>
