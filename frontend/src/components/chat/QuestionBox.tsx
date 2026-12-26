import { forwardRef, type KeyboardEvent, type ReactNode, useImperativeHandle, useRef } from 'react';

type QuestionBoxProps = {
  id?: string;
  label: string;
  describedBy?: string;
  placeholder: string;
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  submitLabel: string;
  // Why nothing can be sent now; typing stays possible.
  blocked?: string | null;
  isLoading: boolean;
  onStop?: () => void;
  above?: ReactNode; // in the box, over what is typed
  children?: ReactNode; // beside the button: what applies to the next question
};

/** The box a question or a task is typed in: Enter sends, Shift+Enter starts a new line. */
export const QuestionBox = forwardRef<HTMLTextAreaElement, QuestionBoxProps>(function QuestionBox(
  { id, label, describedBy, placeholder, value, onChange, onSubmit, submitLabel, blocked = null, isLoading, onStop, above, children },
  ref,
) {
  const box = useRef<HTMLTextAreaElement | null>(null);
  useImperativeHandle(ref, () => box.current as HTMLTextAreaElement);

  const submit = () => {
    if (isLoading || blocked) {
      return;
    }
    box.current?.focus(); // the button pressed is about to be replaced
    if (value.trim()) {
      onSubmit();
    }
  };

  const handleKeyDown = (event: KeyboardEvent) => {
    // Enter also accepts a word in input methods for Japanese, Chinese and others (229: Safari).
    const composing = event.nativeEvent.isComposing || event.keyCode === 229;
    if (event.key === 'Enter' && !event.shiftKey && !composing) {
      event.preventDefault();
      if (!event.repeat) {
        submit();
      }
    }
  };

  return (
    <div className="question-box-place">
      <form
        className="question-box"
        onSubmit={(event) => {
          event.preventDefault();
          submit();
        }}
      >
        {above}
        <textarea
          aria-describedby={describedBy}
          aria-label={label}
          id={id}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={placeholder}
          ref={box}
          rows={2}
          value={value}
        />
        <div className="question-box-row">
          {children}
          {/* While a question runs, Stop takes the button's place, so it stays put as the draft grows.
              Separate keys: Stop never inherits the focus, so a second Enter does nothing, and the
              second click of a double-click (detail 2) does not stop the question. */}
          {isLoading && onStop ? (
            <button
              className="main-button"
              key="stop"
              onClick={(event) => {
                if (event.detail <= 1) {
                  box.current?.focus();
                  onStop();
                }
              }}
              type="button"
            >
              Stop
            </button>
          ) : (
            <button className="main-button" disabled={isLoading || Boolean(blocked)} key="send" type="submit">
              {submitLabel}
            </button>
          )}
        </div>
        {blocked ? <p className="question-box-blocked">{blocked}</p> : null}
      </form>
    </div>
  );
});
