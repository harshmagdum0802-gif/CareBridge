import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import type { ReactNode } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import type { ReferenceData, RiskTier, SystemStatus, User, UserRole } from '../types/api';
import { api, getUserId, isSignedIn, setSignedIn, setUserId as persistUserId } from './api';

export type Theme = 'light' | 'dark';
/** The three product personas. Every staff role maps to one of them for navigation. */
export type Persona = 'coordinator' | 'clinician' | 'admin';

export const ROLE_LABEL: Record<UserRole, string> = {
  clinician: 'Clinician',
  coordinator: 'Care coordinator',
  pharmacist: 'Pharmacist',
  nurse: 'Nurse',
  social_worker: 'Social worker',
  admin: 'Administrator',
};
export const PERSONA_LABEL: Record<Persona, string> = { coordinator: 'Care Coordinator', clinician: 'Clinician', admin: 'Administrator' };

export function personaOf(role: UserRole | undefined): Persona {
  if (role === 'clinician') return 'clinician';
  if (role === 'admin') return 'admin';
  return 'coordinator';
}

interface Session {
  user: User | null;
  userId: number;
  users: User[];
  persona: Persona;
  switchUser: (id: number) => void;
  /** Demo sign-in: there is no auth backend, so signing in selects the acting staff member. */
  signedIn: boolean;
  signIn: (id: number) => void;
  signOut: () => void;
  theme: Theme;
  toggleTheme: () => void;
  reference: ReferenceData | undefined;
  status: SystemStatus | undefined;
  /** Mirror of the backend rule (ARCHITECTURE 7): who may sign off which target. */
  canReview: (tier: RiskTier, target: 'risk_flag' | 'plan' | 'discharge_summary') => boolean;
  currency: string;
}

const Ctx = createContext<Session | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient();
  const [userId, setUid] = useState<number>(getUserId());
  const [signedIn, setSigned] = useState<boolean>(isSignedIn());
  const [theme, setTheme] = useState<Theme>(() => (document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light'));

  const reference = useQuery({ queryKey: ['reference'], queryFn: api.reference, staleTime: Infinity });
  const status = useQuery({ queryKey: ['system-status'], queryFn: api.systemStatus, refetchInterval: 60_000 });

  const users = useMemo(() => reference.data?.users ?? [], [reference.data]);
  const user = useMemo(() => users.find((u) => u.id === userId) ?? null, [users, userId]);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem('cb.theme', theme);
    } catch {
      /* ignore */
    }
  }, [theme]);

  const switchUser = useCallback(
    (id: number) => {
      persistUserId(id);
      setUid(id);
      // Permissions (can_review) and "me" filters depend on the acting user.
      void qc.invalidateQueries();
    },
    [qc],
  );

  const signIn = useCallback(
    (id: number) => {
      setSignedIn(true);
      setSigned(true);
      switchUser(id);
    },
    [switchUser],
  );

  const signOut = useCallback(() => {
    setSignedIn(false);
    setSigned(false);
  }, []);

  const value = useMemo<Session>(() => {
    const role = user?.role;
    return {
      user,
      userId,
      users,
      persona: personaOf(role),
      switchUser,
      signedIn,
      signIn,
      signOut,
      theme,
      toggleTheme: () => setTheme((t) => (t === 'dark' ? 'light' : 'dark')),
      reference: reference.data,
      status: status.data,
      canReview: (tier, target) => {
        if (!role) return false;
        if (role === 'clinician') return true;
        return role === 'coordinator' && target === 'plan' && (tier === 'low' || tier === 'moderate');
      },
      currency: reference.data?.currency ?? 'USD',
    };
  }, [user, userId, users, switchUser, signedIn, signIn, signOut, theme, reference.data, status.data]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useSession(): Session {
  const c = useContext(Ctx);
  if (!c) throw new Error('useSession outside SessionProvider');
  return c;
}
