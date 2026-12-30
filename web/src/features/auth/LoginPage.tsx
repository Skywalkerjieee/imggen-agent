import './login.css'
import { CircleAlert, LoaderCircle, ArrowRight, UserRound, Layers3 } from 'lucide-react'

export function LoginPage({
  error,
  loading,
  showAccountSwitch,
  onLogin,
  onSwitchAccount,
}: {
  error: string | null
  loading: boolean
  showAccountSwitch: boolean
  onLogin: () => void
  onSwitchAccount: () => void
}) {
  return (
    <main className="login-page" data-testid="login-page">
      <div className="login-art" aria-hidden="true">
        <p>01　 /　 微光山湖</p>
      </div>
      <section className="login-panel" aria-labelledby="login-title">
        <div className="login-brand">
          <span className="brand-mark" aria-hidden="true"><Layers3 size={23} /></span>
          <span className="brand-name">ImgGen Agent</span>
        </div>
        <div className="login-copy">
          <h1 id="login-title">欢迎回来</h1>
          <p>登录创作工作台，继续你的图像创作。</p>
        </div>
        {error && <div className="login-error" role="alert"><CircleAlert size={17} aria-hidden="true" /><span>{error}</span></div>}
        <button className="login-action" type="button" onClick={onLogin} disabled={loading} data-testid="oidc-login-button">
          {loading ? <LoaderCircle className="spin" size={17} aria-hidden="true" /> : <ArrowRight size={17} aria-hidden="true" />}
          <span>{loading ? '正在登录…' : '登录工作台'}</span>
        </button>
        {showAccountSwitch && (
          <button
            className="login-switch-account"
            type="button"
            onClick={onSwitchAccount}
            disabled={loading}
            data-testid="oidc-switch-account-button"
          >
            <UserRound size={16} aria-hidden="true" />
            <span>更换账号</span>
          </button>
        )}
        <p className="login-note">请使用受邀账号登录</p>
      </section>
    </main>
  )
}
