import { act, render, renderHook, screen } from '@testing-library/react';
import { afterEach, expect, test, vi } from 'vitest';
import CrashScreen from '../components/CrashScreen';
import { useNativeDialogs, type NativeDialogs } from './native';

afterEach(() => {
  delete window.pywebview;
});

test('the bridge is not used until its functions are there', () => {
  // pywebview creates `api` empty and fills it later; calling token() in between
  // blanked the whole window (v0.3.1).
  const api = {} as NativeDialogs;
  window.pywebview = { api };
  const { result } = renderHook(() => useNativeDialogs());
  expect(result.current).toBeNull();
  Object.assign(api, {
    token: () => Promise.resolve('t'),
    pick_folder: () => Promise.resolve(null),
    pick_files: () => Promise.resolve([]),
  });
  act(() => {
    window.dispatchEvent(new CustomEvent('pywebviewready'));
  });
  expect(result.current).toBe(api);
});

test('an error while drawing shows a message, not a blank window', () => {
  const quiet = vi.spyOn(console, 'error').mockImplementation(() => {});
  const Broken = () => {
    throw new Error('broken');
  };
  render(
    <CrashScreen>
      <Broken />
    </CrashScreen>
  );
  expect(screen.getByRole('alert').textContent).toContain('broken');
  quiet.mockRestore();
});
