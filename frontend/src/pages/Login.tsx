import { useEffect, useMemo, useRef, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { Navigate, useLocation, useNavigate } from 'react-router-dom';
import { ArrowRight, Check, Eye, EyeOff, KeyRound, LoaderCircle, Lock, Mail, ShieldAlert, ShieldCheck, Sparkles } from 'lucide-react';
import type { User, UserRole } from '../types/api';
import { PERSONA_LABEL, personaOf, useSession } from '../lib/session';
import type { Persona } from '../lib/session';
import { Avatar, cx } from '../components/ui';

type Provider = 'google' | 'microsoft';
type Phase = { kind: 'idle' } | { kind: 'password' } | { kind: 'oauth'; provider: Provider } | { kind: 'done'; user: User };

const PROVIDER_LABEL: Record<Provider, string> = { google: 'Google', microsoft: 'Microsoft' };
/** Which seeded role each simulated identity provider resolves to. */
const PROVIDER_ROLE: Record<Provider, UserRole> = { google: 'clinician', microsoft: 'coordinator' };
const OAUTH_DELAY_MS = 1100;
const SUCCESS_DELAY_MS = 900;
const MIN_PASSWORD = 4;

function GoogleMark() {
  return (
    <svg width="18" height="18" viewBox="0 0 48 48" aria-hidden>
      <path fill="#FFC107" d="M43.6 20.5H42V20H24v8h11.3C33.7 32.7 29.2 36 24 36c-6.6 0-12-5.4-12-12s5.4-12 12-12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 12.9 4 4 12.9 4 24s8.9 20 20 20 20-8.9 20-20c0-1.3-.1-2.4-.4-3.5z" />
      <path fill="#FF3D00" d="m6.3 14.7 6.6 4.8C14.7 15.1 19 12 24 12c3.1 0 5.8 1.2 7.9 3.1l5.7-5.7C34 6.1 29.3 4 24 4 16.3 4 9.7 8.3 6.3 14.7z" />
      <path fill="#4CAF50" d="M24 44c5.2 0 9.9-2 13.4-5.2l-6.2-5.2C29.2 35.1 26.7 36 24 36c-5.2 0-9.6-3.3-11.3-7.9l-6.5 5C9.5 39.6 16.2 44 24 44z" />
      <path fill="#1976D2" d="M43.6 20.5H42V20H24v8h11.3c-.8 2.2-2.2 4.2-4.1 5.6l6.2 5.2C37 39.2 44 34 44 24c0-1.3-.1-2.4-.4-3.5z" />
    </svg>
  );
}

function MicrosoftMark() {
  return (
    <svg width="17" height="17" viewBox="0 0 23 23" aria-hidden>
      <path fill="#F35325" d="M1 1h10v10H1z" />
      <path fill="#81BC06" d="M12 1h10v10H12z" />
      <path fill="#05A6F0" d="M1 12h10v10H1z" />
      <path fill="#FFBA08" d="M12 12h10v10H12z" />
    </svg>
  );
}

const STARS = Array.from({ length: 34 }, (_, i) => {
  const r = (n: number) => ((Math.sin(i * 12.9898 + n * 78.233) * 43758.5453) % 1 + 1) % 1;
  return { left: `${(r(1) * 100).toFixed(2)}%`, top: `${(r(2) * 100).toFixed(2)}%`, size: r(3) > 0.8 ? 3 : 2, delay: `${(r(4) * 4).toFixed(2)}s` };
});
const TICKS = Array.from({ length: 48 }, (_, i) => i * 7.5);

/** Live radar dial: counter-rotating rings around a pulsing core. */
function RadarDial() {
  return (
    <svg className="login-dial" viewBox="0 0 300 300" aria-hidden>
      <defs>
        <radialGradient id="login-core" cx="50%" cy="50%" r="50%">
          <stop offset="0%" stopColor="#b9adff" />
          <stop offset="55%" stopColor="#7c6cf0" />
          <stop offset="100%" stopColor="#7c6cf0" stopOpacity="0" />
        </radialGradient>
      </defs>
      <g className="login-spin login-spin-60">
        {TICKS.map((a) => (
          <line key={a} x1="150" y1="8" x2="150" y2={a % 30 === 0 ? 20 : 15} stroke="#8b7cf6" strokeOpacity={a % 30 === 0 ? 0.9 : 0.45} strokeWidth={a % 30 === 0 ? 2 : 1.2} transform={`rotate(${a} 150 150)`} />
        ))}
      </g>
      <circle cx="150" cy="150" r="128" fill="none" stroke="#8b7cf6" strokeOpacity="0.18" />
      <g className="login-spin login-spin-18">
        <circle cx="150" cy="150" r="116" fill="none" stroke="#9d8cff" strokeWidth="4" strokeLinecap="round" strokeDasharray="46 30" />
      </g>
      <g className="login-spin login-spin-rev-12">
        <circle cx="150" cy="150" r="104" fill="none" stroke="#4f8df5" strokeWidth="2.4" strokeLinecap="round" strokeDasharray="70 140" strokeOpacity="0.85" />
      </g>
      <g className="login-spin login-spin-rev-30">
        <circle cx="150" cy="150" r="92" fill="none" stroke="#8b7cf6" strokeOpacity="0.5" strokeDasharray="2 6" />
      </g>
      <g className="login-spin login-spin-24">
        <circle cx="150" cy="34" r="4" fill="#58bfb3" />
        <circle cx="150" cy="266" r="3" fill="#8b7cf6" />
      </g>
      <circle cx="150" cy="150" r="64" fill="#7c6cf0" fillOpacity="0.1" stroke="#8b7cf6" strokeOpacity="0.45" />
      <circle cx="150" cy="150" r="44" fill="#7c6cf0" fillOpacity="0.14" stroke="#9d8cff" strokeOpacity="0.6" />
      <circle className="login-core" cx="150" cy="150" r="30" fill="url(#login-core)" />
      <circle cx="150" cy="150" r="15" fill="#8f80ff" />
    </svg>
  );
}

function AgentBubble() {
  const { status } = useSession();
  const active = status?.database.active_encounters;
  const lines = useMemo(() => [
    active ? `I'm watching ${active.toLocaleString()} active encounters right now.` : "I'm watching today's discharges right now.",
    'Risk scores refreshed. The highest tiers are at the top of the worklist.',
    'Drafting cited care plans. Nothing goes live without a clinician.',
  ], [active]);
  const [i, setI] = useState(0);
  useEffect(() => {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const t = window.setInterval(() => setI((n) => (n + 1) % lines.length), 3800);
    return () => window.clearInterval(t);
  }, [lines.length]);
  return (
    <div className="login-stagger relative z-10 max-w-[440px]" style={{ animationDelay: '520ms' }}>
      <div className="mb-2.5 flex items-center gap-2.5">
        <span className="flex h-9 w-9 items-center justify-center rounded-full border border-[#8b7cf6]/50 bg-[#8b7cf6]/15">
          <span className="login-live h-3 w-3 rounded-full bg-[#9d8cff]" />
        </span>
        <span className="text-[15px] font-semibold">CareBridge agent</span>
        <span className="flex items-center gap-1.5 text-[12.5px] text-white/60"><span className="h-1.5 w-1.5 rounded-full bg-[#4f8df5]" />On shift</span>
      </div>
      <p key={i} className="login-bubble m-0 rounded-[14px] border border-white/10 bg-[#101014]/85 px-4 py-3 text-[14.5px] leading-snug backdrop-blur" aria-live="polite">{lines[i]}</p>
    </div>
  );
}

function BrandScene() {
  const chips = [
    { label: 'Risk scoring', style: { right: '5%', top: '49%' }, delay: '0s' },
    { label: 'Evidence retrieval', style: { right: '36%', top: '57%' }, delay: '1.2s' },
    { label: 'Safety critic', style: { right: '4%', bottom: '9%' }, delay: '2.1s' },
    { label: 'Plan drafted', style: { left: '8%', bottom: '17%' }, delay: '0.6s' },
  ];
  return (
    <div className="login-scene absolute inset-0" aria-hidden>
      {STARS.map((s, i) => (
        <span key={i} className="login-star" style={{ left: s.left, top: s.top, width: s.size, height: s.size, animationDelay: s.delay }} />
      ))}
      <div className="login-anchor">
        <span className="login-ring" style={{ width: 900, height: 900 }} />
        <span className="login-ring" style={{ width: 680, height: 680 }} />
        <span className="login-ring" style={{ width: 480, height: 480 }} />
        <RadarDial />
      </div>
      {chips.map((c) => (
        <span key={c.label} className="login-chip" style={{ ...c.style, animationDelay: c.delay }}>
          <Sparkles size={13} className="text-[#9d8cff]" />{c.label}
        </span>
      ))}
    </div>
  );
}

function BrandPanel() {
  const { status } = useSession();
  return (
    <aside className="login-brand relative hidden overflow-hidden lg:flex lg:flex-col lg:justify-between" aria-label="About CareBridge">
      <BrandScene />
      <div className="relative z-10 flex items-center gap-3 login-stagger" style={{ animationDelay: '60ms' }}>
        <span className="flex h-11 w-11 items-center justify-center rounded-[12px] bg-white/15 backdrop-blur">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden><path d="M2 15c3.5 0 3.5-7 7-7s3.5 7 7 7 3.5-7 6-7" /></svg>
        </span>
        <span>
          <span className="display block text-[22px] font-semibold leading-none">CareBridge</span>
          <span className="block text-[12px] opacity-75">Readmission intelligence</span>
        </span>
      </div>

      <div className="relative z-10 max-w-[480px]">
        <p className="eyebrow login-stagger text-white/70" style={{ animationDelay: '140ms' }}>Care coordination, before discharge</p>
        <h2 className="login-stagger mt-3 text-[40px] font-semibold leading-[1.08]" style={{ animationDelay: '220ms' }}>
          We don't stop caring<br />when they leave.
        </h2>      </div>

      <AgentBubble />

      <p className="relative z-10 flex items-start gap-2 text-[12px] leading-snug opacity-60">
        <ShieldAlert size={14} className="mt-px shrink-0" aria-hidden />
        <span>{status?.disclaimer ?? 'Clinical decision support on de-identified public data. Synthetic names and contacts. Clinician review required.'}</span>
      </p>
    </aside>
  );
}

function OAuthButton({ provider, icon, busy, disabled, onClick }: { provider: Provider; icon: ReactNode; busy: boolean; disabled: boolean; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} disabled={disabled} aria-busy={busy || undefined}
      className="login-oauth flex h-11 w-full items-center justify-center gap-2.5 rounded-[10px] border border-line-strong bg-surface text-[13.5px] font-semibold text-ink">
      {busy ? <LoaderCircle size={17} className="animate-spin" aria-hidden /> : icon}
      <span>{busy ? `Connecting to ${PROVIDER_LABEL[provider]}...` : `Continue with ${PROVIDER_LABEL[provider]}`}</span>
    </button>
  );
}

export default function Login() {
  const { users, signedIn, signIn } = useSession();
  const nav = useNavigate();
  const loc = useLocation();
  const from = (loc.state as { from?: string } | null)?.from;
  const target = from && from !== '/login' ? from : '/';

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [showPw, setShowPw] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [errors, setErrors] = useState<{ email?: string; password?: string; form?: string }>({});
  const [phase, setPhase] = useState<Phase>({ kind: 'idle' });
  const [shake, setShake] = useState(0);
  const timer = useRef<number | undefined>(undefined);
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const demo = useMemo(() => {
    const pick = (p: Persona) => users.find((u) => personaOf(u.role) === p);
    return (['clinician', 'coordinator', 'admin'] as Persona[]).map((p) => ({ persona: p, user: pick(p) })).filter((d): d is { persona: Persona; user: User } => !!d.user);
  }, [users]);

  if (signedIn && phase.kind !== 'done') return <Navigate to={target} replace />;

  const busy = phase.kind !== 'idle';
  const finish = (user: User) => {
    setPhase({ kind: 'done', user });
    timer.current = window.setTimeout(() => {
      signIn(user.id);
      nav(target, { replace: true });
    }, SUCCESS_DELAY_MS);
  };
  const fail = (next: typeof errors) => {
    setErrors(next);
    setShake((n) => n + 1);
  };

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (busy) return;
    const addr = email.trim().toLowerCase();
    const next: typeof errors = {};
    if (!addr) next.email = 'Enter your work email.';
    else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(addr)) next.email = 'That does not look like an email address.';
    if (!password) next.password = 'Enter your password.';
    else if (password.length < MIN_PASSWORD) next.password = `Use at least ${MIN_PASSWORD} characters.`;
    if (next.email || next.password) return fail(next);
    if (!users.length) return fail({ form: 'The staff directory is not reachable. Check that the backend is running on port 8000.' });
    const user = users.find((u) => u.email.toLowerCase() === addr);
    if (!user) return fail({ email: 'No staff account uses that email. Try one of the demo accounts below.' });
    setErrors({});
    setPhase({ kind: 'password' });
    timer.current = window.setTimeout(() => finish(user), 650);
  };

  const onOAuth = (provider: Provider) => {
    if (busy) return;
    const user = users.find((u) => u.role === PROVIDER_ROLE[provider]) ?? users[0];
    if (!user) return fail({ form: 'The staff directory is not reachable. Check that the backend is running on port 8000.' });
    setErrors({});
    setPhase({ kind: 'oauth', provider });
    timer.current = window.setTimeout(() => finish(user), OAUTH_DELAY_MS);
  };

  const onDemo = (user: User) => {
    if (busy) return;
    setEmail(user.email);
    setPassword('demo-password');
    setErrors({});
    finish(user);
  };

  return (
    <div className="login-root grid min-h-full lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      <BrandPanel />

      <main className="relative flex min-h-full items-center justify-center px-5 py-10 sm:px-10">
        <div className="w-full max-w-[420px]">
          <div className="mb-7 flex items-center gap-2.5 lg:hidden">
            <span className="flex h-10 w-10 items-center justify-center rounded-[11px] bg-accent text-accent-ink">
              <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" aria-hidden><path d="M2 15c3.5 0 3.5-7 7-7s3.5 7 7 7 3.5-7 6-7" /></svg>
            </span>
            <span className="display text-[20px] font-semibold">CareBridge</span>
          </div>

          {phase.kind === 'done' ? (
            <div className="card login-card flex flex-col items-center px-8 py-12 text-center" role="status" aria-live="polite">
              <span className="login-check flex h-16 w-16 items-center justify-center rounded-full bg-accent text-accent-ink">
                <Check size={30} strokeWidth={2.6} aria-hidden />
              </span>
              <h1 className="mt-5 text-[24px] font-semibold">Welcome, {phase.user.name.split(' ').slice(0, 2).join(' ')}</h1>
              <p className="mt-1.5 text-[13.5px] text-ink-2">Opening the {PERSONA_LABEL[personaOf(phase.user.role)].toLowerCase()} view...</p>
              <div className="login-progress mt-6 h-1 w-40 overflow-hidden rounded-full bg-surface-3" aria-hidden><span /></div>
            </div>
          ) : (
            <div key={shake} className={cx('card login-card px-6 py-7 sm:px-8', shake > 0 && 'login-shake')}>
              <div className="login-stagger" style={{ animationDelay: '40ms' }}>
                <p className="eyebrow">Staff sign in</p>
                <h1 className="mt-1.5 text-[28px] font-semibold leading-tight">Welcome back</h1>
                <p className="mt-1 text-[13.5px] text-ink-2">Sign in to your care coordination workspace.</p>
              </div>

              <div className="login-stagger mt-6 grid gap-2.5" style={{ animationDelay: '110ms' }}>
                <OAuthButton provider="google" icon={<GoogleMark />} busy={phase.kind === 'oauth' && phase.provider === 'google'} disabled={busy} onClick={() => onOAuth('google')} />
                <OAuthButton provider="microsoft" icon={<MicrosoftMark />} busy={phase.kind === 'oauth' && phase.provider === 'microsoft'} disabled={busy} onClick={() => onOAuth('microsoft')} />
              </div>

              <div className="login-stagger my-5 flex items-center gap-3 text-[11.5px] font-medium text-ink-3" style={{ animationDelay: '170ms' }}>
                <span className="h-px flex-1 bg-line" /> or sign in with email <span className="h-px flex-1 bg-line" />
              </div>

              <form onSubmit={onSubmit} noValidate className="login-stagger grid gap-4" style={{ animationDelay: '230ms' }}>
                {errors.form && (
                  <p className="rounded-[10px] px-3 py-2 text-[12.5px]" role="alert" style={{ background: 'var(--tier-critical-bg)', color: 'var(--tier-critical-ink)' }}>{errors.form}</p>
                )}
                {notice && !errors.form && (
                  <p className="rounded-[10px] bg-accent-soft px-3 py-2 text-[12.5px] text-accent-text" role="status">{notice}</p>
                )}
                <div>
                  <label className="label" htmlFor="login-email">Work email</label>
                  <div className="login-field relative">
                    <Mail size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-3" aria-hidden />
                    <input id="login-email" type="email" autoComplete="username" className="input h-11 pl-9 text-[14px]" placeholder="name@carebridge.example.org"
                      value={email} onChange={(e) => { setEmail(e.target.value); if (errors.email) setErrors((x) => ({ ...x, email: undefined })); }}
                      aria-invalid={errors.email ? true : undefined} aria-describedby={errors.email ? 'login-email-err' : undefined} disabled={busy} autoFocus />
                  </div>
                  {errors.email && <p id="login-email-err" className="mt-1.5 text-[12px]" style={{ color: 'var(--tier-critical-ink)' }}>{errors.email}</p>}
                </div>
                <div>
                  <div className="flex items-center justify-between">
                    <label className="label" htmlFor="login-password">Password</label>
                    <button type="button" className="mb-[0.3rem] text-[12px] font-semibold text-accent-text hover:underline" onClick={() => setNotice('Password resets go through hospital IT. In this demo, any password of 4 or more characters works with a staff email.')}>
                      Forgot password?
                    </button>
                  </div>
                  <div className="login-field relative">
                    <Lock size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-ink-3" aria-hidden />
                    <input id="login-password" type={showPw ? 'text' : 'password'} autoComplete="current-password" className="input h-11 pl-9 pr-10 text-[14px]" placeholder="Your password"
                      value={password} onChange={(e) => { setPassword(e.target.value); if (errors.password) setErrors((x) => ({ ...x, password: undefined })); }}
                      aria-invalid={errors.password ? true : undefined} aria-describedby={errors.password ? 'login-password-err' : undefined} disabled={busy} />
                    <button type="button" className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded-md p-1.5 text-ink-3 hover:text-ink" onClick={() => setShowPw((s) => !s)} aria-label={showPw ? 'Hide password' : 'Show password'}>
                      {showPw ? <EyeOff size={16} aria-hidden /> : <Eye size={16} aria-hidden />}
                    </button>
                  </div>
                  {errors.password && <p id="login-password-err" className="mt-1.5 text-[12px]" style={{ color: 'var(--tier-critical-ink)' }}>{errors.password}</p>}
                </div>
                <button type="submit" className="btn btn-primary login-submit h-11 w-full text-[14px]" disabled={busy} aria-busy={phase.kind === 'password' || undefined}>
                  {phase.kind === 'password' ? <LoaderCircle size={16} className="animate-spin" aria-hidden /> : <KeyRound size={16} aria-hidden />}
                  {phase.kind === 'password' ? 'Signing in...' : 'Sign in'}
                  {phase.kind !== 'password' && <ArrowRight size={15} className="login-arrow" aria-hidden />}
                </button>
              </form>

              {demo.length > 0 && (
                <div className="login-stagger mt-6 border-t border-line pt-5" style={{ animationDelay: '300ms' }}>
                  <p className="eyebrow mb-2.5">Demo accounts, one click</p>
                  <div className="grid gap-2 sm:grid-cols-3">
                    {demo.map(({ persona, user }) => (
                      <button key={persona} type="button" disabled={busy} onClick={() => onDemo(user)} title={`${user.name}, ${user.title}`}
                        className="login-demo flex items-center gap-2 rounded-[10px] border border-line bg-surface-2 px-2.5 py-2 text-left sm:flex-col sm:items-start sm:gap-1.5">
                        <Avatar user={user} size={26} />
                        <span className="min-w-0">
                          <span className="block text-[12.5px] font-semibold leading-tight">{PERSONA_LABEL[persona]}</span>
                          <span className="block truncate text-[11px] text-ink-3">{user.name}</span>
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              <p className="mt-5 flex items-start gap-1.5 text-[11.5px] leading-snug text-ink-3">
                <ShieldCheck size={13} className="mt-px shrink-0" aria-hidden />
                <span>Demo sign-in. Google and Microsoft are simulated and no credentials leave this device. Each option opens a seeded staff account.</span>
              </p>
            </div>
          )}
        </div>
      </main>
    </div>
  );
}
