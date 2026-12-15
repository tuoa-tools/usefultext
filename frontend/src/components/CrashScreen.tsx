import { Component, type ReactNode } from 'react';

/** Without this, one error while drawing the page leaves the window blank with no message. */
export default class CrashScreen extends Component<{ children: ReactNode }, { error: unknown }> {
  state = { error: null as unknown };

  static getDerivedStateFromError(error: unknown) {
    return { error };
  }

  render() {
    if (this.state.error === null) return this.props.children;
    return (
      <div role="alert" className="mx-auto mt-16 max-w-xl rounded-xl bg-white p-8 shadow-md">
        <h1 className="text-xl font-semibold">Something went wrong showing this page</h1>
        <p className="mt-2 text-slate-600">
          Your documents and corrections are safe. Try again; if it keeps happening, quit and reopen
          the app.
        </p>
        <p className="mt-2 text-sm text-slate-500">{String(this.state.error)}</p>
        <button
          type="button"
          onClick={() => window.location.reload()}
          className="mt-4 rounded-md bg-blue-600 px-4 py-2 font-semibold text-white"
        >
          Try again
        </button>
      </div>
    );
  }
}
