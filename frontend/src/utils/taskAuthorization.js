/**
 * Shared shape for the explicit authorization fields shown at task creation
 * and in task detail.  These values are sent to TaskRuntime as
 * authorizationRef / engagementId / scope and therefore appear in the same
 * TaskView the AI session receives in its task briefing.
 */
export function emptyAuthorizationForm() {
  return {
    authorizationRef: '',
    engagementId: '',
    allowHosts: '',
    excludeHosts: '',
    authorizer: '',
    authorizerContact: '',
    authorizationUrl: '',
    authorizationWindowStart: '',
    authorizationWindowEnd: '',
    authorizationNotes: ''
  }
}

export function splitHostList(value) {
  return [...new Set(String(value || '').split(/[\s,;，；]+/).map((v) => v.trim()).filter(Boolean))]
}

export function buildAuthorizationPayload(form = {}) {
  const scope = {}
  const allowHosts = splitHostList(form.allowHosts)
  const excludeHosts = splitHostList(form.excludeHosts)
  if (allowHosts.length) scope.allow_hosts = allowHosts
  if (excludeHosts.length) scope.exclude_hosts = excludeHosts
  if (String(form.authorizer || '').trim()) scope.authorizer = String(form.authorizer).trim()
  if (String(form.authorizerContact || '').trim()) scope.authorizer_contact = String(form.authorizerContact).trim()
  if (String(form.authorizationUrl || '').trim()) scope.authorization_url = String(form.authorizationUrl).trim()
  if (String(form.authorizationNotes || '').trim()) scope.authorization_notes = String(form.authorizationNotes).trim()
  if (String(form.authorizationWindowStart || '').trim()) {
    scope.authorization_window_start = String(form.authorizationWindowStart).trim()
  }
  if (String(form.authorizationWindowEnd || '').trim()) {
    scope.authorization_window_end = String(form.authorizationWindowEnd).trim()
  }
  const rawEngagement = String(form.engagementId ?? '').trim()
  const engagementId = rawEngagement ? Number(rawEngagement) : null
  return {
    authorizationRef: String(form.authorizationRef || '').trim(),
    engagementId: Number.isInteger(engagementId) && engagementId > 0 ? engagementId : null,
    scope
  }
}

export function authorizationValidationError(form = {}) {
  if (!String(form.authorizationRef || '').trim()) {
    return '请填写授权凭证引用（授权书编号、SRC 工单号或众测项目 ID）'
  }
  if (!splitHostList(form.allowHosts).length) {
    return '请明确填写允许的目标白名单（域名或主机列表）'
  }
  const rawEngagement = String(form.engagementId ?? '').trim()
  if (rawEngagement && (!Number.isInteger(Number(rawEngagement)) || Number(rawEngagement) <= 0)) {
    return 'engagementId 必须是正整数或留空'
  }
  return ''
}

export function authorizationFormFromTask(task = {}) {
  const scope = task.scope && typeof task.scope === 'object' ? task.scope : {}
  const list = (value) => Array.isArray(value) ? value.join(', ') : String(value || '')
  return {
    authorizationRef: String(task.authorizationRef || scope.authorization_ref || ''),
    engagementId: task.engagementId != null ? String(task.engagementId) : '',
    allowHosts: list(scope.allow_hosts),
    excludeHosts: list(scope.exclude_hosts),
    authorizer: String(scope.authorizer || ''),
    authorizerContact: String(scope.authorizer_contact || ''),
    authorizationUrl: String(scope.authorization_url || ''),
    authorizationWindowStart: String(scope.authorization_window_start || ''),
    authorizationWindowEnd: String(scope.authorization_window_end || ''),
    authorizationNotes: String(scope.authorization_notes || '')
  }
}

export function hasAuthorizationInfo(task = {}) {
  const scope = task.scope && typeof task.scope === 'object' ? task.scope : {}
  return Boolean(
    String(task.authorizationRef || scope.authorization_ref || '').trim() &&
    (Array.isArray(scope.allow_hosts) && scope.allow_hosts.length)
  )
}
