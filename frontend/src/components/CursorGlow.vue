<template>
  <!-- 主光点：立刻跟随光标 -->
  <div ref="dotRef" class="cursor-dot" aria-hidden="true"></div>
  <!-- 光晕：延迟跟随，产生"拖尾感" -->
  <div ref="haloRef" class="cursor-halo" aria-hidden="true"></div>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount } from 'vue'

const dotRef = ref(null)
const haloRef = ref(null)

let mouseX = -100
let mouseY = -100
let haloX = -100
let haloY = -100
let rafId = 0
let active = false

const onMouseMove = (e) => {
  mouseX = e.clientX
  mouseY = e.clientY
  if (!active) {
    active = true
    dotRef.value?.classList.add('is-active')
    haloRef.value?.classList.add('is-active')
  }
}

const onMouseLeave = () => {
  active = false
  dotRef.value?.classList.remove('is-active')
  haloRef.value?.classList.remove('is-active')
}

function loop() {
  // 光点直接跟手
  if (dotRef.value) {
    dotRef.value.style.transform = `translate3d(${mouseX}px, ${mouseY}px, 0) translate(-50%, -50%)`
  }
  // 光晕延迟插值（0.12 系数 = 平滑跟随）
  haloX += (mouseX - haloX) * 0.12
  haloY += (mouseY - haloY) * 0.12
  if (haloRef.value) {
    haloRef.value.style.transform = `translate3d(${haloX}px, ${haloY}px, 0) translate(-50%, -50%)`
  }
  rafId = requestAnimationFrame(loop)
}

onMounted(() => {
  // 触屏设备不启用
  if (window.matchMedia('(pointer: coarse)').matches) return
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return

  window.addEventListener('mousemove', onMouseMove, { passive: true })
  document.addEventListener('mouseleave', onMouseLeave)
  rafId = requestAnimationFrame(loop)
})

onBeforeUnmount(() => {
  window.removeEventListener('mousemove', onMouseMove)
  document.removeEventListener('mouseleave', onMouseLeave)
  cancelAnimationFrame(rafId)
})
</script>

<style>
/* 全局定位在 body 之外的高层 */
.cursor-dot,
.cursor-halo {
  position: fixed;
  top: 0;
  left: 0;
  pointer-events: none;
  z-index: 9999;
  opacity: 0;
  transition: opacity 0.4s ease;
  will-change: transform;
}

.cursor-dot.is-active,
.cursor-halo.is-active {
  opacity: 1;
}

/* 内层亮心 */
.cursor-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: radial-gradient(circle, #00d4ff 0%, #4f8cf7 60%, transparent 100%);
  box-shadow:
    0 0 12px rgba(0, 212, 255, 0.9),
    0 0 24px rgba(0, 212, 255, 0.5),
    0 0 40px rgba(79, 140, 247, 0.3);
  mix-blend-mode: screen;
}

/* 外层光晕 */
.cursor-halo {
  width: 320px;
  height: 320px;
  border-radius: 50%;
  background: radial-gradient(
    circle,
    rgba(0, 212, 255, 0.10) 0%,
    rgba(79, 140, 247, 0.06) 30%,
    rgba(167, 139, 250, 0.03) 60%,
    transparent 75%
  );
  filter: blur(8px);
  mix-blend-mode: screen;
}

/* 触屏/降级不启用 */
@media (pointer: coarse), (prefers-reduced-motion: reduce) {
  .cursor-dot, .cursor-halo { display: none; }
}
</style>
