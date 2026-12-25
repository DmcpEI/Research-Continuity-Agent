import { type ReactNode, useId, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  type AnswerLength,
  type ApiModelsResponse,
  type ApiSettings,
  type ApiSettingsChange,
  changeSettings,
  errorText,
  getAgentModels,
  getModels,
  getSettings,
  selectAgentModel,
  selectModel,
} from '../../api/client';
import { ANSWER_LENGTH_LABELS, ANSWER_LENGTHS } from '../chat/answerLength';
import { Backup, LibraryHealth } from './LibraryCare';

const KEEP_ALIVE = [
  { value: '60', label: '1 minute' },
  { value: '300', label: '5 minutes' },
  { value: '1800', label: '30 minutes' },
  { value: '-1', label: 'Until Ollama stops' },
];

/** Ollama's "5m" as the seconds the list uses; any other value as it is. */
export function keepAliveValue(value: number | string): string {
  const text = String(value);
  const minutes = /^(\d+)m$/.exec(text);
  if (text.startsWith('-')) {
    return '-1'; // Ollama takes any negative time as no end
  }
  return minutes ? String(Number(minutes[1]) * 60) : text;
}

type Note = { text: string; failed?: boolean };

/** What holds for new questions and tasks. Every change is saved at once. */
export function SettingsView({ isOpen }: { isOpen: boolean }) {
  const queryClient = useQueryClient();
  // What became of the last change, by setting: "Saved" stands beside what changed.
  const [notes, setNotes] = useState<Record<string, Note | undefined>>({});
  const note = (name: string, next?: Note) => setNotes((previous) => ({ ...previous, [name]: next }));

  // The page is mounted from the start, but asks only once it is opened.
  const { data: settings, isError, refetch } = useQuery({ queryKey: ['settings'], queryFn: getSettings, enabled: isOpen });
  const { data: models, isError: modelsFailed } = useQuery({ queryKey: ['models'], queryFn: getModels, enabled: isOpen });
  const { data: agentModels, isError: agentModelsFailed } = useQuery({
    queryKey: ['agent-models'],
    queryFn: getAgentModels,
    enabled: isOpen,
  });

  const { mutate: change } = useMutation({
    mutationKey: ['settings'],
    scope: { id: 'settings' }, // one after the other, so the last choice is the one kept
    mutationFn: (values: ApiSettingsChange) => changeSettings(values),
    onMutate: async (values) => {
      await queryClient.cancelQueries({ queryKey: ['settings'] });
      const before = queryClient.getQueryData<ApiSettings>(['settings']);
      queryClient.setQueryData<ApiSettings>(['settings'], (now) => now && { ...now, ...values });
      Object.keys(values).forEach((name) => note(name));
      return before;
    },
    onSuccess: (_saved, values) => Object.keys(values).forEach((name) => note(name, { text: 'Saved' })),
    onError: (error, values, before) => {
      queryClient.setQueryData(['settings'], before); // the control shows what holds
      Object.keys(values).forEach((name) => note(name, { text: `Not saved: ${errorText(error)}`, failed: true }));
    },
    onSettled: () => {
      if (queryClient.isMutating({ mutationKey: ['settings'] }) === 1) {
        void queryClient.invalidateQueries({ queryKey: ['settings'] });
        void queryClient.invalidateQueries({ queryKey: ['status'] }); // the question box shows the length
      }
    },
  });

  const { mutate: pickModel, variables: picking, isPending: isPicking } = useMutation({
    mutationFn: ({ forTasks, model }: { forTasks: boolean; model: string }) =>
      forTasks ? selectAgentModel(model) : selectModel(model),
    onMutate: ({ forTasks }) => note(forTasks ? 'agent' : 'model', { text: 'Checking…' }),
    onSuccess: async (_picked, { forTasks }) => {
      await queryClient.invalidateQueries({ queryKey: [forTasks ? 'agent-models' : 'models'] });
      void queryClient.invalidateQueries({ queryKey: ['status'] });
      note(forTasks ? 'agent' : 'model', { text: 'Saved' });
    },
    onError: (error, { forTasks, model }) =>
      note(forTasks ? 'agent' : 'model', { text: `${model} is not used: ${errorText(error)}`, failed: true }),
  });
  const picked = (forTasks: boolean) => (isPicking && picking?.forTasks === forTasks ? picking.model : undefined);

  if (!settings) {
    return (
      <section aria-label="Settings" className="settings">
        <h1>Settings</h1>
        {isError ? (
          <p role="alert">
            The settings could not be loaded.{' '}
            <button className="plain-button" onClick={() => void refetch()} type="button">
              Try again
            </button>
          </p>
        ) : (
          <p>Loading the settings…</p>
        )}
      </section>
    );
  }

  const keep = keepAliveValue(settings.llm_keep_alive);
  return (
    <section aria-label="Settings" className="settings">
      <h1>Settings</h1>
      <p>
        These hold for new questions and for tasks, and are kept when RCA restarts. A model or a length chosen while
        asking counts for that conversation only.
      </p>

      <h2>Models</h2>
      <Row label="Model for answers" note={notes.model}>
        {(id) => (
          <ModelSelect
            current={picked(false) ?? models?.current}
            failed={modelsFailed}
            id={id}
            models={models}
            onPick={(model) => pickModel({ forTasks: false, model })}
          />
        )}
      </Row>
      <Row help="Only models that can use tools are listed." label="Model for tasks" note={notes.agent}>
        {(id) => (
          <ModelSelect
            current={picked(true) ?? agentModels?.current}
            failed={modelsFailed || agentModelsFailed}
            id={id}
            models={agentModels && models}
            onPick={(model) => pickModel({ forTasks: true, model })}
            only={agentModels?.models}
          />
        )}
      </Row>
      {settings.backend === 'ollama' ? (
        <Row
          help="Longer: the next question starts at once. Shorter: the memory it takes, some GB, is sooner free for other programs."
          label="Keep the model in memory after an answer"
          note={notes.llm_keep_alive}
        >
          {(id) => (
            <select id={id} onChange={(event) => change({ llm_keep_alive: Number(event.target.value) })} value={keep}>
              {KEEP_ALIVE.some(({ value }) => value === keep) ? null : (
                <option value={keep}>{/^\d+$/.test(keep) ? `${keep} seconds` : keep}</option>
              )}
              {KEEP_ALIVE.map(({ value, label }) => (
                <option key={value} value={value}>
                  {label}
                </option>
              ))}
            </select>
          )}
        </Row>
      ) : null}

      <h2>Answers</h2>
      <Row label="Usual length" note={notes.answer_length}>
        {(id) => (
          <select
            id={id}
            onChange={(event) => change({ answer_length: event.target.value as AnswerLength })}
            value={settings.answer_length}
          >
            {ANSWER_LENGTHS.map((length) => (
              <option key={length} value={length}>
                {ANSWER_LENGTH_LABELS[length]}
              </option>
            ))}
          </select>
        )}
      </Row>
      <Row
        help="When an answer says that something is missing, the model reads it once more to see whether it still gives part of what you asked. Those answers take a few seconds longer; without the check, RCA goes by the wording alone."
        label="Check answers that admit a gap"
        note={notes.facts_check_enabled}
      >
        {(id) => (
          <input
            checked={settings.facts_check_enabled}
            id={id}
            onChange={(event) => change({ facts_check_enabled: event.target.checked })}
            type="checkbox"
          />
        )}
      </Row>

      <h2>Access</h2>
      <Row
        help={`Only in ${settings.files_folder}, and only while a task runs.`}
        label="Tasks may read files"
        note={notes.enable_filesystem_tools}
      >
        {(id) => (
          <input
            checked={settings.enable_filesystem_tools}
            id={id}
            onChange={(event) => change({ enable_filesystem_tools: event.target.checked })}
            type="checkbox"
          />
        )}
      </Row>
      <Row
        help="Used by “Add by arXiv ID or DOI” in the Library. It sends the number you type, nothing from your library."
        label="RCA may download papers"
        note={notes.enable_downloads}
      >
        {(id) => (
          <input
            checked={settings.enable_downloads}
            id={id}
            onChange={(event) => change({ enable_downloads: event.target.checked })}
            type="checkbox"
          />
        )}
      </Row>

      <h2>Library</h2>
      <LibraryHealth />
      <Backup folder={settings.data_folder} />
    </section>
  );
}

type RowProps = { label: string; help?: string; note?: Note; children: (id: string) => ReactNode };

function Row({ label, help, note, children }: RowProps) {
  const id = useId();
  return (
    <div className="setting">
      <div>
        <label htmlFor={id}>{label}</label>
        {help ? <p>{help}</p> : null}
        {note?.failed ? (
          <p className="setting-problem" role="alert">
            {note.text}
          </p>
        ) : null}
      </div>
      <div className="setting-control">
        {/* Always mounted, so a screen reader hears the change. */}
        <span role="status">{note && !note.failed ? note.text : ''}</span>
        {children(id)}
      </div>
    </div>
  );
}

type ModelSelectProps = {
  id: string;
  models?: ApiModelsResponse;
  only?: string[];
  current?: string;
  failed: boolean;
  onPick: (model: string) => void;
};

function ModelSelect({ id, models, only, current, failed, onPick }: ModelSelectProps) {
  const names = (options: { name: string }[] = []) =>
    options.map(({ name }) => name).filter((name) => !only || only.includes(name));
  const groups = [
    { label: 'Recommended for RCA', options: names(models?.recommended) },
    { label: 'Other installed models', options: names(models?.other) },
  ].filter(({ options }) => options.length > 0);
  // The model in use can be missing from the list: removed from Ollama, or not able to use tools.
  const isListed = groups.some(({ options }) => options.includes(current ?? ''));
  return (
    <select disabled={!models} id={id} onChange={(event) => onPick(event.target.value)} value={current ?? ''}>
      {isListed ? null : <option value={current ?? ''}>{current ?? (failed ? 'Could not be loaded' : 'Loading…')}</option>}
      {groups.map(({ label, options }) => (
        <optgroup key={label} label={label}>
          {options.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </optgroup>
      ))}
    </select>
  );
}
