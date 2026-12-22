<template>
  <svg
    class="dragon-mark"
    :class="{ 'is-still': !animated }"
    :data-test="decorative ? undefined : 'dragon-mark'"
    :role="decorative ? undefined : 'img'"
    :aria-label="decorative ? undefined : 'AIAS 原创龙首徽标'"
    :aria-hidden="decorative ? 'true' : undefined"
    viewBox="0 0 256 256"
    xmlns="http://www.w3.org/2000/svg"
  >
    <defs>
      <!-- 单色符号：白色块面取并集，黑色负形直接镂空出背景 -->
      <mask :id="id('mark')" maskUnits="userSpaceOnUse" x="0" y="0" width="256" height="256">
        <g fill="#fff">
          <path class="dragon-horn dragon-horn--main" :d="HORN_MAIN" />
          <path class="dragon-horn dragon-horn--rear" :d="HORN_REAR" />
          <path class="dragon-head" :d="HEAD_PATH" />
          <path class="dragon-jaw" :d="JAW_PATH" />
          <path v-for="(tooth, index) in TEETH" :key="`tooth-${index}`" class="dragon-tooth" :d="tooth" />
        </g>
        <g fill="#000">
          <path class="dragon-eye-cut" :d="EYE_CUT" />
          <path
            v-for="(carve, index) in CARVES"
            :key="`carve-${index}`"
            :d="carve.d"
            fill="none"
            stroke="#000"
            :stroke-width="carve.width"
            stroke-linecap="round"
            stroke-linejoin="round"
          />
        </g>
      </mask>
      <filter :id="id('eyeBlur')" x="-120%" y="-120%" width="340%" height="340%">
        <feGaussianBlur stdDeviation="4" />
      </filter>
    </defs>

    <!-- 石墨黑 / 银灰单色块面：颜色完全继承 currentColor，随主题自动反转 -->
    <rect
      class="dragon-silhouette"
      x="0"
      y="0"
      width="256"
      height="256"
      fill="currentColor"
      :mask="`url(#${id('mark')})`"
    />

    <!-- 点睛：极小的 Apple 蓝眼睛，只在负形眼窝内发一点微光 -->
    <g class="dragon-eye" aria-hidden="true">
      <ellipse
        class="dragon-eye-halo"
        cx="186"
        cy="110"
        rx="13"
        ry="6.5"
        fill="var(--blue)"
        :filter="`url(#${id('eyeBlur')})`"
      />
      <path class="dragon-eye-iris" :d="EYE_BLUE" />
    </g>
  </svg>
</template>

<script setup>
import { useId } from 'vue'

defineProps({
  /** 欢迎页等静态场景传 false：保留徽标本身，不播放眼睛微光动效。 */
  animated: {
    type: Boolean,
    default: true
  },
  /** 纯装饰水印传 true：从无障碍树与 data-test 中隐去，避免重复的徽标节点。 */
  decorative: {
    type: Boolean,
    default: false
  }
})

const uid = useId().replace(/[^a-zA-Z0-9_-]/g, '')
const id = (name) => `aias-dragon-${uid}-${name}`

/*
 * 原创龙首徽标（朝右侧脸，张口露齿）：
 * 所有坐标为本项目手绘的 256×256 符号网格，追求粗体块面与清晰负形，
 * 不是写实插画或折纸装甲；小尺寸下只保留龙角、眉骨、张口、利齿、颈棘的轮廓记忆点。
 */

/** 主角：与头骨相连、向上后方掠起的主龙角。 */
const HORN_MAIN = 'M 136 66 C 112 42 76 24 16 12 C 42 38 66 64 94 88 Z'

/** 副角：更低、更短的一支后掠角，拉开双角层次。 */
const HORN_REAR = 'M 108 78 C 84 66 54 60 14 66 C 40 82 62 98 82 114 Z'

/**
 * 龙首主体：吻尖 → 额骨 → 后脑 → 三枚后掠颈棘 → 颈根 → 咽喉 → 上颚底面。
 */
const HEAD_PATH =
  'M 240 118 L 202 94 L 166 72 L 132 62 C 122 60 112 64 102 76 ' +
  'L 22 84 L 78 112 L 12 132 L 70 154 L 28 188 L 86 184 L 74 250 ' +
  'L 116 198 C 122 176 130 158 140 148 L 176 142 L 212 140 L 228 144 Z'

/** 独立下颌：从喉部铰点向右下方伸出，与上颚之间留出张口的楔形负空间。 */
const JAW_PATH =
  'M 112 180 C 126 162 148 158 166 166 L 200 178 L 238 188 L 216 210 L 170 202 L 114 192 Z'

/** 利齿：上颚两颗长獠牙 + 一颗小齿，下颚两颗朝上的反咬齿，彼此错位留白。 */
const TEETH = [
  'M 156 143 L 176 142 L 166 160 Z',
  'M 190 140 L 212 140 L 200 169 Z',
  'M 216 141 L 227 144 L 220 154 Z',
  'M 178 171 L 196 176 L 186 154 Z',
  'M 208 181 L 222 185 L 213 167 Z'
]

/** 眼窝：真正镂空的负形（透出页面背景），蓝色眼睛只占其中很小一块。 */
const EYE_CUT = 'M 160 99 L 198 109 L 188 120 L 163 112 Z'

/** 蓝色虹膜：窄而斜的小色块，小尺寸下只留一点蓝。 */
const EYE_BLUE = 'M 182 107 L 192 110 L 187 116 L 180 111 Z'

/** 结构负形刻线：分开双角与头骨、勾出脸颊转折。 */
const CARVES = [
  { d: 'M 126 76 C 102 64 76 52 46 42', width: 4.5 },
  { d: 'M 148 122 C 142 130 138 140 136 150', width: 4 }
]
</script>

<style scoped>
.dragon-mark {
  display: block;
  width: 100%;
  height: 100%;
  overflow: visible;
  color: var(--text);
}

.dragon-silhouette {
  shape-rendering: geometricPrecision;
}

.dragon-eye-iris {
  fill: var(--blue);
}

.dragon-eye-halo {
  animation: dragon-eye-breathe 5.6s ease-in-out infinite;
}

.dragon-mark.is-still .dragon-eye-halo {
  animation: none;
  opacity: 0.36;
}

@keyframes dragon-eye-breathe {
  0%,
  100% {
    opacity: 0.24;
  }
  50% {
    opacity: 0.5;
  }
}

@media (prefers-reduced-motion: reduce) {
  .dragon-eye-halo {
    animation: none !important;
    opacity: 0.36;
  }
}
</style>
