import { createEvent, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { QuestionBox } from './QuestionBox';

const onSubmit = vi.fn();
function Box(props: { isLoading?: boolean; onStop?: () => void; blocked?: string | null }) {
  const [value, setValue] = useState('');
  return (
    <QuestionBox
      isLoading={false}
      label="Ask a question"
      onChange={setValue}
      onSubmit={() => onSubmit(value)}
      placeholder=""
      submitLabel="Ask"
      value={value}
      {...props}
    />
  );
}
const box = () => screen.getByRole('textbox', { name: 'Ask a question' });

describe('Question box (step 59)', () => {
  beforeEach(() => onSubmit.mockReset());

  it('sends with Enter and breaks the line with Shift+Enter', async () => {
    const user = userEvent.setup();
    render(<Box />);
    await user.type(box(), 'one{Shift>}{Enter}{/Shift}two{Enter}');
    expect(onSubmit.mock.calls).toEqual([['one\ntwo']]);
  });

  it('keeps the keyboard in the box when a button that then goes away was pressed', async () => {
    const user = userEvent.setup();
    const onStop = vi.fn();
    const { rerender } = render(<Box onStop={onStop} />);
    await user.type(box(), 'one');
    await user.click(screen.getByRole('button', { name: 'Ask' }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    rerender(<Box isLoading onStop={onStop} />);
    expect(box()).toHaveFocus();
    await user.click(screen.getByRole('button', { name: 'Stop' }));
    rerender(<Box onStop={onStop} />);
    expect(onStop).toHaveBeenCalledTimes(1);
    expect(box()).toHaveFocus();
  });

  it('leaves Enter to an input method that is still composing a word', async () => {
    render(<Box />);
    await userEvent.setup().type(box(), 'にほん');
    fireEvent.keyDown(box(), { key: 'Enter', isComposing: true });
    fireEvent.keyDown(box(), { key: 'Enter', keyCode: 229 });
    const held = createEvent.keyDown(box(), { key: 'Enter', repeat: true });
    fireEvent(box(), held);
    expect(onSubmit).not.toHaveBeenCalled();
    expect(held.defaultPrevented).toBe(true); // a held key adds no lines either
  });

  it.each([{ isLoading: true }, { blocked: 'Another question is still being answered.' }])(
    'lets the next question be typed but not sent with %j',
    async (props) => {
      const user = userEvent.setup();
      render(<Box {...props} />);
      await user.type(box(), 'next{Enter}');
      expect(box()).toHaveValue('next');
      expect(onSubmit).not.toHaveBeenCalled();
      expect(screen.getByRole('button', { name: 'Ask' })).toBeDisabled();
    },
  );

  it('goes to the box when there is nothing to send', async () => {
    render(<Box />);
    await userEvent.setup().click(screen.getByRole('button', { name: 'Ask' }));
    expect(onSubmit).not.toHaveBeenCalled();
    expect(box()).toHaveFocus();
  });
});
