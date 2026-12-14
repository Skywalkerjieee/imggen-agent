import { useCallback, useEffect, useState } from 'react'
import { LoaderCircle, Moon, Pencil, PlugZap, Plus, RotateCcw, Save, Sun, Trash2, X } from 'lucide-react'
import type { ApiClient, UserLLMProfile, UserLLMSettings } from '../../shared/api'

type ThemeId = 'dark' | 'light'
function LLMSettingsPanel({ api }: { api: ApiClient }) {
  const [settings, setSettings] = useState<UserLLMSettings | null>(null)
  const [editingId, setEditingId] = useState<string | null | undefined>(undefined)
  const [name, setName] = useState('')
  const [enabled, setEnabled] = useState(false)
  const [baseUrl, setBaseUrl] = useState('')
  const [model, setModel] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [busy, setBusy] = useState(false)
  const [busyProfileId, setBusyProfileId] = useState<string | null>(null)
  const [loading, setLoading] = useState(true)
  const [feedback, setFeedback] = useState<{ kind: 'success' | 'error'; text: string } | null>(null)

  const applySettings = useCallback((next: UserLLMSettings) => {
    setSettings(next)
    if (!next.profiles.length) {
      setEditingId(null)
      setName('')
      setEnabled(true)
      setBaseUrl('https://api.deepseek.com')
      setModel('deepseek-chat')
    } else {
      setEditingId(undefined)
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    void api.getLLMSettings().then((settings) => {
      if (cancelled) return
      applySettings(settings)
    }).catch((error: unknown) => {
      if (!cancelled) setFeedback({ kind: 'error', text: error instanceof Error ? error.message : '无法读取 LLM 设置。' })
    }).finally(() => {
      if (!cancelled) setLoading(false)
    })
    return () => { cancelled = true }
  }, [api, applySettings])

  function startCreate() {
    setName('')
    setEnabled(false)
    setBaseUrl('https://api.deepseek.com')
    setModel('deepseek-chat')
    setApiKey('')
    setFeedback(null)
    setEditingId(null)
  }

  function startEdit(profile: UserLLMProfile) {
    setName(profile.name)
    setEnabled(profile.enabled)
    setBaseUrl(profile.baseUrl)
    setModel(profile.model)
    setApiKey('')
    setFeedback(null)
    setEditingId(profile.id)
  }

  function closeEditor() {
    setFeedback(null)
    setApiKey('')
    setEditingId(settings?.profiles.length ? undefined : null)
  }

  async function saveSettings() {
    setBusy(true)
    setFeedback(null)
    try {
      const values = { name, enabled, baseUrl, model, ...(apiKey.trim() ? { apiKey } : {}) }
      const saved = editingId === null
        ? await api.createLLMProfile(values)
        : await api.updateLLMProfile(editingId!, values)
      setSettings(saved)
      setApiKey('')
      setEditingId(undefined)
      setFeedback({ kind: 'success', text: 'LLM 配置已保存。' })
    } catch (error) {
      setFeedback({ kind: 'error', text: error instanceof Error ? error.message : '保存 LLM 设置失败。' })
    } finally {
      setBusy(false)
    }
  }

  async function resetSettings() {
    if (!window.confirm('确定删除全部自定义 LLM 配置吗？')) return
    setBusy(true)
    setFeedback(null)
    try {
      await api.resetLLMSettings()
      const settings = await api.getLLMSettings()
      applySettings(settings)
      setApiKey('')
      setFeedback({ kind: 'success', text: '已删除全部自定义 LLM 配置。' })
    } catch (error) {
      setFeedback({ kind: 'error', text: error instanceof Error ? error.message : '恢复默认配置失败。' })
    } finally {
      setBusy(false)
    }
  }

  async function toggleProfile(profile: UserLLMProfile, nextEnabled: boolean) {
    setBusyProfileId(profile.id)
    setFeedback(null)
    try {
      setSettings(await api.setLLMProfileEnabled(profile.id, nextEnabled))
      setFeedback({ kind: 'success', text: nextEnabled ? `已启用 ${profile.name}。` : '已停用自定义 LLM，将使用服务默认配置。' })
    } catch (error) {
      setFeedback({ kind: 'error', text: error instanceof Error ? error.message : '更新启用状态失败。' })
    } finally {
      setBusyProfileId(null)
    }
  }

  async function testProfile(profile: UserLLMProfile) {
    setBusyProfileId(profile.id)
    setFeedback(null)
    try {
      const result = await api.testLLMProfile(profile.id)
      setFeedback({ kind: 'success', text: `${profile.name} 连接成功，模型：${result.model}` })
    } catch (error) {
      setFeedback({ kind: 'error', text: error instanceof Error ? error.message : `${profile.name} 连接失败。` })
    } finally {
      setBusyProfileId(null)
    }
  }

  async function deleteProfile(profile: UserLLMProfile) {
    if (!window.confirm(`确定删除 LLM 配置“${profile.name}”吗？`)) return
    setBusyProfileId(profile.id)
    setFeedback(null)
    try {
      await api.deleteLLMProfile(profile.id)
      const next = await api.getLLMSettings()
      applySettings(next)
      setFeedback({ kind: 'success', text: `已删除 ${profile.name}。` })
    } catch (error) {
      setFeedback({ kind: 'error', text: error instanceof Error ? error.message : '删除 LLM 配置失败。' })
    } finally {
      setBusyProfileId(null)
    }
  }

  const editingProfile = settings?.profiles.find((profile) => profile.id === editingId)
  const showingEditor = editingId !== undefined
  const activeProfile = settings?.profiles.find((profile) => profile.enabled)

  return (
    <section className='settings-section' aria-labelledby='llm-settings-title'>
      <div className='settings-heading'>
        <div>
          <p className='settings-kicker'>模型服务</p>
          <h2 id='llm-settings-title'>自定义 LLM</h2>
        </div>
        {activeProfile
          ? <span className='settings-current'>当前使用：{activeProfile.name}</span>
          : <span className='settings-current'>{settings?.defaultLlmEnabled ? '当前使用服务默认模型' : '尚未启用模型配置'}</span>}
      </div>
      {loading ? <p className='llm-default-note'>正在读取 LLM 配置……</p> : null}
      {!loading && settings?.profiles.length ? (
        <div className='llm-profile-list' aria-busy={busy || Boolean(busyProfileId)}>
          <div className='llm-profile-toolbar'>
            <span>{settings.profiles.length} 个配置</span>
            <button className='theme-option llm-action-primary' type='button' disabled={busy || Boolean(busyProfileId)} onClick={startCreate}><Plus size={15} aria-hidden='true' /><span>新建配置</span></button>
          </div>
          {settings.profiles.map((profile) => (
            <article className={`llm-profile-row${profile.enabled ? ' is-enabled' : ''}`} key={profile.id}>
              <label className='llm-profile-toggle'>
                <input type='checkbox' checked={profile.enabled} disabled={busy || Boolean(busyProfileId)} onChange={(event) => void toggleProfile(profile, event.target.checked)} />
                <span className='llm-profile-copy'><strong>{profile.name}</strong><small>{profile.model} · {profile.baseUrl}</small></span>
              </label>
              <span className={`llm-profile-state${profile.enabled ? ' is-enabled' : ''}`}>{profile.enabled ? '使用中' : '已停用'}</span>
              <div className='llm-profile-actions'>
                <button className='theme-option' type='button' disabled={busy || Boolean(busyProfileId)} onClick={() => void testProfile(profile)} title={`测试 ${profile.name} 的连接`}><PlugZap size={14} aria-hidden='true' /><span>测试连接</span></button>
                <button className='theme-option llm-icon-action' type='button' disabled={busy || Boolean(busyProfileId)} onClick={() => startEdit(profile)} aria-label={`编辑 ${profile.name}`} title='编辑'><Pencil size={14} aria-hidden='true' /></button>
                <button className='theme-option llm-icon-action is-danger' type='button' disabled={busy || Boolean(busyProfileId)} onClick={() => void deleteProfile(profile)} aria-label={`删除 ${profile.name}`} title='删除'><Trash2 size={14} aria-hidden='true' /></button>
              </div>
            </article>
          ))}
        </div>
      ) : null}
      {!loading && showingEditor ? (
        <div className='llm-editor' aria-busy={busy}>
          <div className='llm-editor-heading'><h3>{editingId === null ? '新建 LLM 配置' : '编辑 LLM 配置'}</h3>{settings?.profiles.length ? <button className='llm-icon-button' type='button' aria-label='关闭' title='关闭' onClick={closeEditor}><X size={16} aria-hidden='true' /></button> : null}</div>
          <div className='llm-settings-form'>
            <label className='llm-field'><span>配置名称</span><input type='text' value={name} onChange={(event) => setName(event.target.value)} placeholder='例如：DeepSeek' disabled={busy} /></label>
            <label className='llm-field'><span>API 转发地址（Base URL）</span><input type='url' value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} placeholder='https://api.deepseek.com' disabled={busy} /></label>
            <label className='llm-field'><span>模型名称</span><input type='text' value={model} onChange={(event) => setModel(event.target.value)} placeholder='deepseek-chat' disabled={busy} /><small>参考图像分析会使用当前启用的模型，所选模型需要支持图片输入。</small></label>
            <label className='llm-field'><span>API Key</span><input type='password' value={apiKey} onChange={(event) => setApiKey(event.target.value)} autoComplete='new-password' placeholder={editingProfile?.apiKeyConfigured ? '已保存，留空则保持不变' : '输入服务商 API Key'} disabled={busy} /><small>密钥在服务端加密保存，不会在页面读取时回显。</small></label>
            <label className='llm-enabled-option'><input type='checkbox' checked={enabled} onChange={(event) => setEnabled(event.target.checked)} disabled={busy} /><span>保存后启用此配置</span></label>
            <div className='llm-settings-actions'>
              <button className='theme-option llm-action-primary' type='button' disabled={busy || !name.trim() || !baseUrl.trim() || !model.trim() || (editingId === null && !apiKey.trim())} onClick={() => void saveSettings()}>{busy ? <LoaderCircle size={15} className='spin' aria-hidden='true' /> : <Save size={15} aria-hidden='true' />}<span>保存配置</span></button>
              {settings?.profiles.length ? <button className='theme-option' type='button' disabled={busy} onClick={closeEditor}><X size={14} aria-hidden='true' /><span>取消</span></button> : null}
            </div>
          </div>
        </div>
      ) : null}
      {feedback && <p className={`llm-feedback is-${feedback.kind}`} role='status'>{feedback.text}</p>}
      <p className='llm-default-note'>
        {settings?.defaultLlmEnabled
          ? '停用所有自定义配置后将使用服务默认模型。'
          : '停用所有自定义配置后将使用服务默认配置；当前服务未启用默认 LLM。'}
      </p>
      {settings?.profiles.length && !showingEditor ? <button className='llm-reset-all' type='button' disabled={busy || Boolean(busyProfileId)} onClick={() => void resetSettings()}><RotateCcw size={13} aria-hidden='true' />删除全部自定义配置</button> : null}
    </section>
  )
}

export function SettingsPage({ api, theme, onThemeChange }: { api: ApiClient; theme: ThemeId; onThemeChange: (theme: ThemeId) => void }) {
  return (
    <div className="page-body settings-page" data-testid="settings-page">
      <section className="settings-section" aria-labelledby="appearance-title">
        <div className="settings-heading">
          <div>
            <p className="settings-kicker">外观</p>
            <h2 id="appearance-title">主题</h2>
          </div>
          <span className="settings-current">当前：{theme === 'dark' ? '深色' : '浅色'}</span>
        </div>
        <div className="theme-switcher" role="radiogroup" aria-label="主题">
          <button className={`theme-option${theme === 'dark' ? ' is-active' : ''}`} type="button" role="radio" aria-checked={theme === 'dark'} data-testid="theme-dark" onClick={() => onThemeChange('dark')}>
            <Moon size={17} aria-hidden="true" />
            <span>深色</span>
          </button>
          <button className={`theme-option${theme === 'light' ? ' is-active' : ''}`} type="button" role="radio" aria-checked={theme === 'light'} data-testid="theme-light" onClick={() => onThemeChange('light')}>
            <Sun size={17} aria-hidden="true" />
            <span>浅色</span>
          </button>
        </div>
      </section>
      <LLMSettingsPanel api={api} />
    </div>
  )
}
