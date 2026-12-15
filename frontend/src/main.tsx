import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ApiError } from './api';
import App from './App';
import CrashScreen from './components/CrashScreen';
import './index.css';

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      // A 4xx is an answer ("choose a library folder first"), not a hiccup: don't retry it.
      retry: (count, error) => count < 1 && !(error instanceof ApiError && error.status < 500),
      refetchOnWindowFocus: false,
    },
  },
});

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <CrashScreen>
      <QueryClientProvider client={queryClient}>
        <App />
      </QueryClientProvider>
    </CrashScreen>
  </StrictMode>
);
