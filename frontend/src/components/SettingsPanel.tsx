import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';
import {
  getDictionary,
  getSettings,
  saveDictionary,
  saveSettings,
  type AddMode,
  type AppSettings,
  type Columns,
  type PdfReader,
} from '../api';
import { useNativeDialogs } from '../lib/native';
import { compactInputClass, headerButton } from '../lib/ui';
import ErrorText from './ErrorText';

export default function SettingsPanel({ onSaved }: { onSaved?: () => void }) {
  const settings = useQuery({ queryKey: ['settings'], queryFn: getSettings });
  if (settings.isError) return <ErrorText error={settings.error} />;
  if (!settings.data) return <p className="text-slate-500">Loading…</p>;
  return (
    <div className="space-y-6">
      <SettingsForm initial={settings.data} onSaved={onSaved} />
      <IgnoredWords />
    </div>
  );
}

/** The words a person has vouched for: never flagged as suspects, in any document here. */
function IgnoredWords() {
  const qc = useQueryClient();
  const words = useQuery({ queryKey: ['dictionary'], queryFn: getDictionary });
  const save = useMutation({
    mutationFn: saveDictionary,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['dictionary'] });
      qc.invalidateQueries({ queryKey: ['document'] });
      qc.invalidateQueries({ queryKey: ['page'] });
    },
  });
  const list = words.data?.words ?? [];
  return (
    <section>
      <h3 className="text-sm font-medium">Ignored words</h3>
      <p className="text-xs text-slate-500">
        Names and words the spelling check should never flag. Add them with “Ignore” in the editor;
        remove one here.
      </p>
      {list.length === 0 ? (
        <p className="mt-1 text-sm text-slate-500">None yet.</p>
      ) : (
        <ul className="mt-2 flex flex-wrap gap-1.5">
          {list.map((w) => (
            <li
              key={w}
              className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 text-sm"
            >
              {w}
              <button
                type="button"
                aria-label={`Stop ignoring ${w}`}
                title="Stop ignoring"
                className="text-slate-500 hover:text-red-700"
                onClick={() => save.mutate(list.filter((x) => x !== w))}
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      <ErrorText error={save.error} />
    </section>
  );
}

function SettingsForm({ initial, onSaved }: { initial: AppSettings; onSaved?: () => void }) {
  const qc = useQueryClient();
  const [libraryDir, setLibraryDir] = useState(initial.library_dir ?? initial.default_library_dir);
  const [addMode, setAddMode] = useState<AddMode>(initial.add_mode);
  const [pdfDpi, setPdfDpi] = useState(String(initial.pdf_dpi));
  const [minConf, setMinConf] = useState(String(initial.min_page_conf));
  const [blur, setBlur] = useState(String(initial.blur_threshold));
  const [columns, setColumns] = useState<Columns>(initial.columns ?? 'auto');
  const [pdfReader, setPdfReader] = useState<PdfReader>(initial.pdf_reader ?? 'auto');
  const native = useNativeDialogs();

  const save = useMutation({
    mutationFn: () =>
      saveSettings({
        library_dir: libraryDir,
        add_mode: addMode,
        pdf_dpi: Number(pdfDpi),
        min_page_conf: Number(minConf),
        blur_threshold: Number(blur),
        columns,
        pdf_reader: pdfReader,
      }),
    onSuccess: () => {
      qc.invalidateQueries();
      onSaved?.();
    },
  });

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        save.mutate();
      }}
    >
      <label className="block">
        <span className="text-sm font-medium">Library folder</span>
        <span className="flex gap-2">
          <input
            className={`${compactInputClass} flex-1`}
            value={libraryDir}
            onChange={(e) => setLibraryDir(e.target.value)}
          />
          {native && (
            <button
              type="button"
              className={headerButton}
              onClick={async () => {
                const chosen = await native.pick_folder();
                if (chosen) setLibraryDir(chosen);
              }}
            >
              Choose…
            </button>
          )}
        </span>
        <span className="text-xs text-slate-500">
          One sub-folder per document. Move it later and everything comes along.
        </span>
      </label>
      <fieldset>
        <legend className="text-sm font-medium">When adding files from a folder</legend>
        {(['copy', 'move'] as AddMode[]).map((mode) => (
          <label key={mode} className="mr-4 inline-flex items-center gap-1.5 text-sm">
            <input
              type="radio"
              name="add_mode"
              checked={addMode === mode}
              onChange={() => setAddMode(mode)}
            />
            {mode === 'copy' ? 'Copy them into the library' : 'Move them into the library'}
          </label>
        ))}
      </fieldset>
      <fieldset>
        <legend className="text-sm font-medium">Columns</legend>
        {(['auto', '1'] as Columns[]).map((mode) => (
          <label key={mode} className="mr-4 inline-flex items-center gap-1.5 text-sm">
            <input
              type="radio"
              name="columns"
              checked={columns === mode}
              onChange={() => setColumns(mode)}
            />
            {mode === 'auto' ? 'Split a page at a clear gap between columns' : 'Always one column'}
          </label>
        ))}
        <span className="block text-xs text-slate-500">
          Magazines and reports set text in columns; photographed book pages don’t. Applies to pages
          read from now on — “Read again” re-reads the ones already done.
        </span>
      </fieldset>
      <fieldset>
        <legend className="text-sm font-medium">PDFs</legend>
        {(['auto', 'ocr'] as PdfReader[]).map((mode) => (
          <label key={mode} className="mr-4 inline-flex items-center gap-1.5 text-sm">
            <input
              type="radio"
              name="pdf_reader"
              checked={pdfReader === mode}
              onChange={() => setPdfReader(mode)}
            />
            {mode === 'auto'
              ? 'Use the PDF’s own text, and read tables row by row'
              : 'Read every page as a picture'}
          </label>
        ))}
        <span className="block text-xs text-slate-500">
          Scanned pages are read by OCR either way. Applies to pages read from now on.
        </span>
      </fieldset>
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="block">
          <span className="text-sm font-medium">PDF resolution (dpi)</span>
          <input
            className={compactInputClass}
            type="number"
            min={72}
            max={600}
            value={pdfDpi}
            onChange={(e) => setPdfDpi(e.target.value)}
          />
        </label>
        <label className="block">
          <span className="text-sm font-medium">Read-quality gate</span>
          <input
            className={compactInputClass}
            type="number"
            min={0}
            max={1}
            step={0.05}
            value={minConf}
            onChange={(e) => setMinConf(e.target.value)}
          />
          <span className="text-xs text-slate-500">Pages below this are flagged.</span>
        </label>
        <label className="block">
          <span className="text-sm font-medium">Blur threshold</span>
          <input
            className={compactInputClass}
            type="number"
            min={0}
            step={5}
            value={blur}
            onChange={(e) => setBlur(e.target.value)}
          />
          <span className="text-xs text-slate-500">Sharpness below this looks blurry.</span>
        </label>
      </div>
      <ErrorText error={save.error} />
      <div className="flex items-center gap-3">
        <button
          type="submit"
          disabled={save.isPending}
          className="rounded-md bg-blue-600 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-700 disabled:opacity-50"
        >
          Save
        </button>
        {save.isSuccess && <span className="text-sm text-green-700">Saved.</span>}
      </div>
    </form>
  );
}
