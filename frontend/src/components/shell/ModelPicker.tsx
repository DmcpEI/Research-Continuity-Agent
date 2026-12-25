import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import {
  ApiError,
  type ApiModelOption,
  getAgentModels,
  getModels,
  selectAgentModel,
} from '../../api/client';
import { saveToStorage } from '../../storage';

const AGENT_MODEL_STORAGE_KEY = 'rca-current-agent-model';

type ModelPickerProps = {
  // Tasks have a model of their own, which must be able to call tools.
  forTasks: boolean;
  // The open conversation's model; the server's default without one.
  chatModel?: string;
  // Every question carries its conversation's model, so this choice needs no server.
  onChatModel: (model: string) => void;
  disabled: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
};

/** The model in use, and the list to change it. */
export function ModelPicker({ forTasks, chatModel, onChatModel, disabled, open, onOpenChange }: ModelPickerProps) {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const boxRef = useRef<HTMLDivElement | null>(null);
  const buttonRef = useRef<HTMLButtonElement | null>(null);

  const { data: models, isError: modelsFailed } = useQuery({ queryKey: ['models'], queryFn: getModels, staleTime: 30_000 });
  const { data: agentModels, isError: agentModelsFailed } = useQuery({
    queryKey: ['agent-models'],
    queryFn: getAgentModels,
    staleTime: 30_000,
    enabled: forTasks,
  });

  const { mutate: pickForTasks, isPending } = useMutation({
    mutationFn: selectAgentModel,
    onError: (failure, model) => {
      // A saved model the server refuses would otherwise be asked for again on every visit.
      if (window.localStorage.getItem(AGENT_MODEL_STORAGE_KEY) === model) {
        window.localStorage.removeItem(AGENT_MODEL_STORAGE_KEY);
      }
      setError(`${model}: ${failure instanceof ApiError ? failure.detail : String(failure)}`);
    },
    onSuccess: (result) => {
      setError(null);
      saveToStorage(AGENT_MODEL_STORAGE_KEY, result.model);
      void queryClient.invalidateQueries({ queryKey: ['agent-models'] });
      // Not the list of another page, opened while the server was busy.
      if (open && forTasks) {
        close();
      }
    },
  });

  const close = () => {
    onOpenChange(false);
    buttonRef.current?.focus();
  };

  const pick = (model: string) => {
    if (isPending) {
      return;
    }
    if (forTasks) {
      pickForTasks(model);
    } else {
      onChatModel(model);
      close();
    }
  };

  // An open list or an old refusal belongs to the page it was opened on.
  useEffect(() => {
    onOpenChange(false);
    setError(null);
  }, [forTasks, onOpenChange]);

  // Restore this browser's task model once for each model the server reports: a server that
  // restarts on another model reports a new value, so the restore runs again.
  const serverAgentModel = agentModels?.current;
  const restoredFor = useRef<string | null>(null);
  useEffect(() => {
    if (!forTasks) {
      restoredFor.current = null;
      return;
    }
    if (!serverAgentModel || serverAgentModel === restoredFor.current || isPending) {
      return;
    }
    restoredFor.current = serverAgentModel;
    const stored = window.localStorage.getItem(AGENT_MODEL_STORAGE_KEY);
    if (stored && stored !== serverAgentModel) {
      pickForTasks(stored);
    }
  }, [forTasks, isPending, pickForTasks, serverAgentModel]);

  useEffect(() => {
    if (!open) {
      return;
    }
    const onMouseDown = (event: MouseEvent) => {
      if (!boxRef.current?.contains(event.target as Node)) {
        onOpenChange(false);
      }
    };
    window.addEventListener('mousedown', onMouseDown);
    return () => window.removeEventListener('mousedown', onMouseDown);
  }, [onOpenChange, open]);

  const current = forTasks ? serverAgentModel : (chatModel ?? models?.current);
  const usable = (options: ApiModelOption[] | undefined) =>
    (options ?? []).filter((option) => !forTasks || agentModels?.models?.includes(option.name));
  const groups = [
    { label: 'Recommended for RCA', options: usable(models?.recommended) },
    { label: 'Other installed models', options: usable(models?.other) },
  ].filter(({ options }) => options.length > 0);

  const loaded = models && (!forTasks || agentModels);
  const emptyText = loaded
    ? 'No models found. Install one with Ollama.'
    : modelsFailed || agentModelsFailed
      ? 'The list of models could not be loaded.'
      : 'Loading the list of models…';

  return (
    <div
      className="model-picker"
      onKeyDown={(event) => {
        if (event.key === 'Escape' && open) {
          close();
        }
      }}
      ref={boxRef}
    >
      <span className="model-picker-label">{forTasks ? 'Model for tasks' : 'Model for answers'}</span>
      <button
        aria-expanded={open}
        aria-label={`Choose model, now ${current ?? 'unknown'}`}
        className="model-picker-button"
        disabled={disabled}
        onClick={() => onOpenChange(!open)}
        ref={buttonRef}
        type="button"
      >
        <span>{current ?? '…'}</span>
        <span className="model-picker-change">Change</span>
      </button>
      {open ? (
        <div className="model-picker-list">
          {error && forTasks ? (
            <p className="model-picker-error" role="alert">
              {error}
            </p>
          ) : null}
          {groups.length === 0 ? <p>{emptyText}</p> : null}
          {groups.map(({ label, options }) => (
            <section aria-label={label} key={label}>
              <h3>{label}</h3>
              {options.map((option) => (
                <button
                  // Not `disabled`: that drops the focus, and Escape would no longer close the list.
                  aria-disabled={isPending}
                  aria-pressed={option.name === current}
                  key={option.name}
                  onClick={() => pick(option.name)}
                  title={option.reasons.join(', ')}
                  type="button"
                >
                  {option.name}
                  {option.name === current ? <span aria-hidden="true">in use</span> : null}
                </button>
              ))}
            </section>
          ))}
        </div>
      ) : null}
    </div>
  );
}
