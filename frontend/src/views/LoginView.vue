<script setup>
import { onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'

import { safeRedirect } from '@/router'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

const form = ref({ username: '', password: '' })
const errorText = ref('')
const submitting = ref(false)
const showPassword = ref(false)
const usernameInput = ref(null)

onMounted(() => {
  usernameInput.value?.focus()
})

async function onSubmit() {
  if (submitting.value) return

  errorText.value = ''
  const username = form.value.username.trim()

  if (!username || !form.value.password) {
    errorText.value = '请输入用户名和密码'
    return
  }

  submitting.value = true
  try {
    await auth.signIn({ username, password: form.value.password })
    await router.replace(safeRedirect(route.query.redirect))
  } catch (err) {
    // 后端对"账号不存在"和"密码错误"返回同一提示，这里原样展示
    errorText.value = err.message || '登录失败，请稍后重试'
    form.value.password = ''
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div class="login-page">
    <section class="intro">
      <div class="intro-inner">
        <div class="mark">CXR</div>
        <h1>胸片病灶分析与辅助诊断系统</h1>
        <p class="lead">
          共享编码器的多任务框架，同时输出病灶类别与病灶区域，
          以热力图与掩膜呈现模型判断依据，辅助影像科医师阅片与报告撰写。
        </p>

        <ul class="features">
          <li>
            <strong>分类与定位同源</strong>
            <span>两路输出源自同一份特征，结论与关注区域可互相印证</span>
          </li>
          <li>
            <strong>全流程可追溯</strong>
            <span>每次推理记录模型版本，每次修改记录操作人与时间</span>
          </li>
          <li>
            <strong>审签分工</strong>
            <span>医师撰写、上级签发，双签流程与科室实际做法一致</span>
          </li>
        </ul>
      </div>
    </section>

    <section class="panel">
      <form class="card" @submit.prevent="onSubmit">
        <h2>账号登录</h2>
        <p class="subtitle">请使用院内分配的账号登录</p>

        <div v-if="errorText" class="alert" role="alert">{{ errorText }}</div>

        <label class="field">
          <span>用户名</span>
          <input
            ref="usernameInput"
            v-model="form.username"
            type="text"
            autocomplete="username"
            placeholder="请输入用户名"
            :disabled="submitting"
          />
        </label>

        <label class="field">
          <span>密码</span>
          <div class="password-wrap">
            <input
              v-model="form.password"
              :type="showPassword ? 'text' : 'password'"
              autocomplete="current-password"
              placeholder="请输入密码"
              :disabled="submitting"
            />
            <button
              type="button"
              class="toggle"
              :aria-label="showPassword ? '隐藏密码' : '显示密码'"
              @click="showPassword = !showPassword"
            >
              {{ showPassword ? '隐藏' : '显示' }}
            </button>
          </div>
        </label>

        <button type="submit" class="submit" :disabled="submitting">
          {{ submitting ? '登录中…' : '登录' }}
        </button>

        <p class="disclaimer">
          本系统为科研原型，仅供科研与教学使用，不作为临床诊断依据。
        </p>
      </form>
    </section>
  </div>
</template>

<style scoped>
.login-page {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 0.85fr);
  height: 100vh;
  background: var(--color-bg);
}

/* ---- 左侧介绍 ---- */
.intro {
  display: flex;
  align-items: center;
  padding: 56px 64px;
  background: linear-gradient(150deg, #16202b 0%, #1e3350 55%, #24456b 100%);
  color: #e8edf4;
  overflow: hidden;
}

.intro-inner {
  max-width: 480px;
}

.mark {
  display: inline-grid;
  place-items: center;
  width: 44px;
  height: 44px;
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.12);
  border: 1px solid rgba(255, 255, 255, 0.18);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.6px;
  margin-bottom: 22px;
}

.intro h1 {
  margin: 0 0 14px;
  font-size: 25px;
  font-weight: 600;
  line-height: 1.45;
  letter-spacing: 0.3px;
}

.lead {
  margin: 0 0 30px;
  font-size: 13.5px;
  line-height: 1.9;
  color: #a9bcd2;
}

.features {
  display: flex;
  flex-direction: column;
  gap: 18px;
  margin: 0;
  padding: 0;
  list-style: none;
}

.features li {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-left: 14px;
  border-left: 2px solid rgba(93, 156, 236, 0.5);
}

.features strong {
  font-size: 13.5px;
  font-weight: 600;
  color: #dbe6f3;
}

.features span {
  font-size: 12.5px;
  line-height: 1.75;
  color: #8fa4bd;
}

/* ---- 右侧表单 ---- */
.panel {
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 32px;
}

.card {
  width: 100%;
  max-width: 360px;
  padding: 34px 32px 26px;
  background: var(--color-panel);
  border: 1px solid var(--color-border);
  border-radius: 10px;
  box-shadow: 0 6px 28px rgba(22, 32, 43, 0.07);
}

.card h2 {
  margin: 0 0 6px;
  font-size: 19px;
  font-weight: 600;
}

.subtitle {
  margin: 0 0 22px;
  font-size: 12.5px;
  color: var(--color-muted);
}

.alert {
  margin-bottom: 16px;
  padding: 9px 12px;
  border: 1px solid #f3c6c6;
  border-radius: var(--radius);
  background: #fdf2f2;
  color: #b4271f;
  font-size: 12.5px;
  line-height: 1.6;
}

.field {
  display: block;
  margin-bottom: 16px;
}

.field > span {
  display: block;
  margin-bottom: 6px;
  font-size: 12.5px;
  color: var(--color-muted);
}

.field input {
  width: 100%;
  height: 38px;
  padding: 0 11px;
  border: 1px solid var(--color-border);
  border-radius: var(--radius);
  background: #fff;
  color: var(--color-text);
  font-size: 13.5px;
  outline: none;
  transition: border-color 0.15s, box-shadow 0.15s;
}

.field input:focus {
  border-color: var(--color-primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.12);
}

.field input:disabled {
  background: #f7f8fa;
  color: var(--color-muted);
}

.password-wrap {
  position: relative;
}

.password-wrap input {
  padding-right: 56px;
}

.toggle {
  position: absolute;
  top: 50%;
  right: 8px;
  transform: translateY(-50%);
  padding: 3px 6px;
  border: none;
  background: transparent;
  color: var(--color-muted);
  font-size: 12px;
  cursor: pointer;
}

.toggle:hover {
  color: var(--color-primary);
}

.submit {
  width: 100%;
  height: 40px;
  margin-top: 6px;
  border: none;
  border-radius: var(--radius);
  background: var(--color-primary);
  color: #fff;
  font-size: 14px;
  font-weight: 500;
  letter-spacing: 1px;
  cursor: pointer;
  transition: background 0.15s;
}

.submit:hover:not(:disabled) {
  background: var(--color-primary-hover);
}

.submit:disabled {
  background: #93b4f0;
  cursor: not-allowed;
}

.disclaimer {
  margin: 20px 0 0;
  padding-top: 14px;
  border-top: 1px solid var(--color-border);
  font-size: 11.5px;
  line-height: 1.7;
  color: var(--color-muted);
  text-align: center;
}

/* 窄屏隐藏介绍页，只留表单 */
@media (max-width: 900px) {
  .login-page {
    grid-template-columns: 1fr;
  }

  .intro {
    display: none;
  }
}
</style>
