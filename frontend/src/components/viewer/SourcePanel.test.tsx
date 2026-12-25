import { fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { SourcePanel } from './SourcePanel';

function Host() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button onClick={() => setOpen(true)} type="button">
        a citation
      </button>
      {open ? <SourcePanel onClose={() => setOpen(false)} sourceId="src:pdf/a" /> : null}
    </>
  );
}

const panel = () => screen.getByRole('complementary', { name: 'Source' });
const drag = (from: number, to: number) => {
  fireEvent.mouseDown(panel().querySelector('.source-panel-resize-handle') as Element, { clientX: from });
  fireEvent.mouseMove(window, { clientX: to });
  fireEvent.mouseUp(window);
};

describe('SourcePanel (step 56)', () => {
  const width = window.innerWidth;
  afterEach(() => {
    window.innerWidth = width;
  });

  it('gives the keyboard back to what opened it', async () => {
    const user = userEvent.setup();
    render(<Host />);
    await user.tab();
    await user.keyboard('{Enter}');
    screen.getByRole('button', { name: 'Close source' }).focus();
    await user.keyboard('{Enter}');
    expect(screen.queryByRole('complementary')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'a citation' })).toHaveFocus();
  });

  it('keeps its width after closing, within the limits of the window', async () => {
    window.innerWidth = 1000; // at most 45% of it
    const user = userEvent.setup();
    render(<Host />);
    await user.click(screen.getByRole('button', { name: 'a citation' }));
    drag(500, 5000);
    expect(panel()).toHaveStyle({ width: '240px' });
    drag(500, 400);
    expect(panel()).toHaveStyle({ width: '340px' });

    await user.click(screen.getByRole('button', { name: 'Close source' }));
    await user.click(screen.getByRole('button', { name: 'a citation' }));
    expect(panel()).toHaveStyle({ width: '340px' });

    drag(500, 0);
    expect(panel()).toHaveStyle({ width: '450px' });
    drag(500, 510); // no dead zone on the way back
    expect(panel()).toHaveStyle({ width: '440px' });
  });
});
