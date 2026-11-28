import { StrictMode } from 'react';
import type { ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import './index.css';
import { ApiRequestError } from './lib/api';
import { SessionProvider, useSession } from './lib/session';
import Login from './pages/Login';
import { ToastProvider } from './components/ui';
import { CitationProvider } from './components/Markdown';
import { Shell } from './components/Shell';
import Dashboard from './pages/Dashboard';
import Worklist from './pages/Worklist';
import Patients from './pages/Patients';
import EncounterPage from './pages/encounter/EncounterPage';
import Review from './pages/Review';
import Followups from './pages/Followups';
import Reminders from './pages/Reminders';
import Intake from './pages/Intake';
import Assistant from './pages/Assistant';
import Knowledge from './pages/Knowledge';
import Agents from './pages/Agents';
import ModelCardPage from './pages/ModelCard';
import Capacity from './pages/Capacity';
import Audit from './pages/Audit';
import SettingsPage from './pages/Settings';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 15_000,
      refetchOnWindowFocus: false,
      retry: (count, error) => {
        // Client errors will not fix themselves; retry transient failures once.
        if (error instanceof ApiRequestError && error.status >= 400 && error.status < 500) return false;
        return count < 1;
      },
    },
  },
});

function RequireAuth({ children }: { children: ReactNode }) {
  const { signedIn } = useSession();
  const loc = useLocation();
  if (!signedIn) return <Navigate to="/login" replace state={{ from: loc.pathname + loc.search }} />;
  return children;
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <ToastProvider>
          <SessionProvider>
            <CitationProvider>
              <Routes>
                <Route path="login" element={<Login />} />
                <Route element={<RequireAuth><Shell /></RequireAuth>}>
                  <Route index element={<Dashboard />} />
                  <Route path="worklist" element={<Worklist />} />
                  <Route path="patients" element={<Patients />} />
                  <Route path="encounters/:id" element={<EncounterPage />} />
                  <Route path="review" element={<Review />} />
                  <Route path="followups" element={<Followups />} />
                  <Route path="reminders" element={<Reminders />} />
                  <Route path="ingest" element={<Intake />} />
                  <Route path="assistant" element={<Assistant />} />
                  <Route path="knowledge" element={<Knowledge />} />
                  <Route path="agents" element={<Agents />} />
                  <Route path="model" element={<ModelCardPage />} />
                  <Route path="capacity" element={<Capacity />} />
                  <Route path="audit" element={<Audit />} />
                  <Route path="settings" element={<SettingsPage />} />
                  <Route path="*" element={<Navigate to="/" replace />} />
                </Route>
              </Routes>
            </CitationProvider>
          </SessionProvider>
        </ToastProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
