import { type FormEvent, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { useMutation, useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { addLabel, errorText } from '../../api/client';
import { LABELS_KEY, useLabels } from '../../hooks/useLabels';
import { toLabels } from '../settings/LabelsEditor';
import { fillTemplate } from './noteText';

/** What an empty note can start with, until something is typed. */
export function StartFrom({ onStart }: { onStart: (text: string) => void }) {
  const templates = useLabels().template;
  const [chosen, setChosen] = useState('');
  return (
    <div aria-label="Start from a template" className="note-templates" role="group">
      {templates.length > 0 ? <span>Start from</span> : null}
      {templates.map(({ id, name, text = '' }) => (
        <button
          aria-pressed={id === chosen}
          className="chip-button"
          key={id}
          onClick={() => {
            setChosen(id === chosen ? '' : id);
            onStart(id === chosen ? '' : fillTemplate(text));
          }}
          type="button"
        >
          {name}
        </button>
      ))}
      <Link className="text-button" to={toLabels('template')}>
        Change templates
      </Link>
    </div>
  );
}

/** Keeps the text of a note as a template, under a name. */
export function SaveAsTemplate({ title, text }: { title: string; text: string }) {
  const queryClient = useQueryClient();
  const [name, setName] = useState<string | null>(null); // null: not asked for
  const opener = useRef<HTMLButtonElement>(null);
  const form = useRef<HTMLFormElement>(null);
  /** The form goes, and the focus with it: back to the button that opened it. */
  const close = () => {
    const isHere = form.current?.contains(document.activeElement);
    flushSync(() => setName(null));
    if (isHere) {
      opener.current?.focus(); // unless one went on writing meanwhile
    }
  };
  const add = useMutation({
    mutationFn: (typed: string) => addLabel('template', { name: typed, text }),
    onSuccess: () => {
      close();
      return queryClient.invalidateQueries({ queryKey: LABELS_KEY });
    },
  });
  const save = (event: FormEvent) => {
    event.preventDefault();
    if (name?.trim() && !add.isPending) {
      add.mutate(name.trim());
    }
  };
  if (name === null) {
    return (
      <>
        <button
          className="text-button"
          onClick={() => {
            add.reset();
            setName(title.trim().slice(0, 40));
          }}
          ref={opener}
          type="button"
        >
          Save as a template
        </button>
        <span className="note-templates" role="status">
          {add.isSuccess ? (
            <>
              {`Saved as “${add.variables}”.`}
              <Link className="text-button" to={toLabels('template')}>
                Change templates
              </Link>
            </>
          ) : null}
        </span>
      </>
    );
  }
  return (
    <form className="label-add note-template-name" onSubmit={save} ref={form}>
      <input aria-label="Name of the template" autoFocus maxLength={40} onChange={(event) => setName(event.target.value)} placeholder="Name of the template" value={name} />
      <button className="chip-button" disabled={!name.trim() || add.isPending} type="submit">
        Save template
      </button>
      <button className="chip-button" onClick={close} type="button">
        Cancel
      </button>
      {add.isError ? (
        <span className="is-problem" role="alert">
          {errorText(add.error)}
        </span>
      ) : null}
    </form>
  );
}
