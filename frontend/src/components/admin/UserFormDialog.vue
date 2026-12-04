<script setup>
import { computed, ref } from 'vue'

import { createUser, updateUser } from '@/api/users'

const props = defineProps({
  mode: { type: String, default: 'create' },
  user: { type: Object, default: null },
  roles: { type: Array, default: () => [] },
})

const emit = defineEmits(['close', 'saved'])

const isEdit = computed(() => props.mode === 'edit')

const form = ref({
  username: props.user?.username || '',
  password: '',
  real_name: props.user?.real_name || '',
  employee_no: props.user?.employee_no || '',
  title: props.user?.title || '',
  department: props.user?.department || '影像科',
})

const selectedRoles = ref((props.user?.roles || []).map((role) => role.code))
const submitting = ref(false)
const errorText = ref('')

function toggleRole(code, checked) {
  if (checked) {
    if (!selectedRoles.value.includes(code)) selectedRoles.value.push(code)
  } else {
    selectedRoles.value = selectedRoles.value.filter((item) => item !== code)
  }
}

async function submit() {
  if (submitting.value) return
  errorText.value = ''

  const realName = form.value.real_name.trim()
  if (!realName) {
    errorText.value = '请填写姓名'
    return
  }
  if (!isEdit.value) {
    const username = form.value.username.trim()
    if (username.length < 3) {
      errorText.value = '用户名至少 3 个字符'
      return
    }
    if (form.value.password.length < 8) {
      errorText.value = '初始密码至少 8 个字符'
      return
    }
  }
  if (!selectedRoles.value.length) {
    errorText.value = '请至少选择一个角色，否则该账号登录后没有任何权限'
    return
  }

  submitting.value = true
  try {
    if (isEdit.value) {
      await updateUser(props.user.id, {
        real_name: realName,
        employee_no: form.value.employee_no.trim() || null,
        title: form.value.title.trim() || null,
        department: form.value.department.trim() || null,
        role_codes: selectedRoles.value,
      })
    } else {
      await createUser({
        username: form.value.username.trim(),
        password: form.value.password,
        real_name: realName,
        employee_no: form.value.employee_no.trim() || null,
        title: form.value.title.trim() || null,
        department: form.value.department.trim() || null,
        role_codes: selectedRoles.value,
      })
    }
    emit('saved')
  } catch (err) {
    errorText.value = err.message || '保存失败'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <div class="mask" @click.self="!submitting && emit('close')">
      <div class="dialog">
        <header class="dialog-head">
          <h2>{{ isEdit ? `编辑用户 · ${user?.username}` : '新增用户' }}</h2>
          <button type="button" class="close" :disabled="submitting" @click="emit('close')">×</button>
        </header>

        <div class="dialog-body">
          <div class="fields">
            <label>
              <span>用户名 <b v-if="!isEdit">*</b></span>
              <input
                v-model="form.username"
                :disabled="isEdit || submitting"
                placeholder="登录用的账号，创建后不可修改"
              />
            </label>
            <label v-if="!isEdit">
              <span>初始密码 <b>*</b></span>
              <input
                v-model="form.password"
                type="password"
                :disabled="submitting"
                placeholder="至少 8 位"
              />
            </label>
            <label>
              <span>姓名 <b>*</b></span>
              <input v-model="form.real_name" :disabled="submitting" placeholder="如 张伟" />
            </label>
            <label>
              <span>工号</span>
              <input v-model="form.employee_no" :disabled="submitting" placeholder="选填" />
            </label>
            <label>
              <span>职称</span>
              <input v-model="form.title" :disabled="submitting" placeholder="如 主治医师" />
            </label>
            <label>
              <span>科室</span>
              <input v-model="form.department" :disabled="submitting" placeholder="如 影像科" />
            </label>
          </div>

          <section class="roles">
            <h3>
              角色 <b>*</b>
              <span class="tip">同一账号可兼多个角色，权限取并集</span>
            </h3>
            <div class="role-list">
              <label v-for="role in roles" :key="role.code" class="role">
                <input
                  type="checkbox"
                  :checked="selectedRoles.includes(role.code)"
                  :disabled="submitting"
                  @change="toggleRole(role.code, $event.target.checked)"
                />
                <div class="role-text">
                  <span class="role-name">{{ role.name }}</span>
                  <span class="role-desc">{{ role.description || role.code }}</span>
                </div>
                <span class="perm-count">{{ role.permissions.length }} 项权限</span>
              </label>
            </div>
          </section>

          <p v-if="errorText" class="alert">{{ errorText }}</p>
        </div>

        <footer class="dialog-foot">
          <button type="button" class="ghost" :disabled="submitting" @click="emit('close')">
            取消
          </button>
          <button type="button" class="primary" :disabled="submitting" @click="submit">
            {{ submitting ? '保存中…' : '保存' }}
          </button>
        </footer>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.mask {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background: rgba(16, 24, 34, 0.45);
}

.dialog {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-width: 580px;
  max-height: 88vh;
  background: var(--color-panel);
  border-radius: 10px;
  box-shadow: 0 18px 48px rgba(16, 24, 34, 0.24);
  overflow: hidden;
}

.dialog-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 15px 18px;
  border-bottom: 1px solid var(--color-border);
}

.dialog-head h2 {
  margin: 0;
  font-size: 14.5px;
  font-weight: 600;
}

.close {
  width: 26px;
  height: 26px;
  border: none;
  border-radius: 4px;
  background: transparent;
  color: var(--color-muted);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}

.close:hover:not(:disabled) {
  background: #f2f4f7;
  color: var(--color-text);
}

.dialog-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 16px 18px;
}

.fields {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px 14px;
}

.fields label {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.fields label > span {
  font-size: 12px;
  color: var(--color-muted);
}

.fields b {
  color: var(--color-danger);
}

.fields input {
  height: 32px;
  padding: 0 9px;
  border: 1px solid var(--color-border);
  border-radius: 4px;
  background: #fff;
  color: var(--color-text);
  font-size: 12.5px;
  outline: none;
}

.fields input:focus {
  border-color: var(--color-primary);
  box-shadow: 0 0 0 3px rgba(37, 99, 235, 0.1);
}

.fields input:disabled {
  background: #f7f8fa;
  color: var(--color-muted);
}

.roles {
  margin-top: 16px;
}

.roles h3 {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin: 0 0 8px;
  font-size: 13px;
  font-weight: 600;
}

.roles b {
  color: var(--color-danger);
}

.tip {
  font-size: 11.5px;
  font-weight: 400;
  color: var(--color-muted);
}

.role-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.role {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 11px;
  border: 1px solid var(--color-border);
  border-radius: 6px;
  cursor: pointer;
}

.role:hover {
  border-color: var(--color-primary);
  background: #fafcff;
}

.role input {
  margin: 0;
  cursor: pointer;
}

.role-text {
  display: flex;
  flex-direction: column;
  flex: 1;
  min-width: 0;
  line-height: 1.4;
}

.role-name {
  font-size: 12.5px;
  font-weight: 500;
}

.role-desc {
  font-size: 11.5px;
  color: var(--color-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.perm-count {
  font-size: 11px;
  color: var(--color-muted);
  flex-shrink: 0;
}

.alert {
  margin: 14px 0 0;
  padding: 8px 11px;
  border: 1px solid #f3c6c6;
  border-radius: 4px;
  background: #fdf2f2;
  color: #b4271f;
  font-size: 12.5px;
  line-height: 1.6;
}

.dialog-foot {
  display: flex;
  justify-content: flex-end;
  gap: 10px;
  padding: 12px 18px;
  border-top: 1px solid var(--color-border);
  background: #fafbfc;
}

.dialog-foot button {
  height: 32px;
  padding: 0 16px;
  border-radius: 4px;
  font-size: 12.5px;
  cursor: pointer;
}

.ghost {
  border: 1px solid var(--color-border);
  background: #fff;
  color: var(--color-text);
}

.primary {
  border: none;
  background: var(--color-primary);
  color: #fff;
}

.primary:hover:not(:disabled) {
  background: var(--color-primary-hover);
}

.dialog-foot button:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}
</style>
