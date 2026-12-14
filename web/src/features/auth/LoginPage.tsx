import { CircleAlert, LoaderCircle, LogIn, UserRound } from 'lucide-react'

export function LoginPage({
  error,
  loading,
  nextPath,
  showAccountSwitch,
  onLogin,
  onSwitchAccount,
}: {
  error: string | null
  loading: boolean
  nextPath: string
  showAccountSwitch: boolean
  onLogin: () => void
  onSwitchAccount: () => void
}) {
  return (
    <main className="login-page" data-testid="login-page">
      <section className="login-panel" aria-labelledby="login-title">
        <div className="login-brand">
          <span className="brand-mark" aria-hidden="true"><span>IG</span></span>
          <span className="brand-name">ImgGen Agent</span>
        </div>
        <div className="login-copy">
          <p className="eyebrow">IMGGEN AGENT / ACCESS</p>
          <h1 id="login-title">登录工作台</h1>
          <p>使用受邀的 OIDC 账号继续。登录后将返回 <code>{nextPath}</code>。</p>
        </div>
        {error && <div className="login-error" role="alert"><CircleAlert size={17} aria-hidden="true" /><span>{error}</span></div>}
        <button className="login-action" type="button" onClick={onLogin} disabled={loading} data-testid="oidc-login-button">
          {loading ? <LoaderCircle className="spin" size={17} aria-hidden="true" /> : <LogIn size={17} aria-hidden="true" />}
          <span>{loading ? '正在连接身份提供方…' : '使用 OIDC 登录'}</span>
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
        <p className="login-note">会话由服务端 Cookie 维护，浏览器不会保存长期 bearer token。</p>
      </section>
    </main>
  )
}
