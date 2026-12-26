import { fireEvent, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { render } from '../../test/render';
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

  const handle = () => screen.getByRole('separator', { name: 'Width of the panel' });
  const open = async () => {
    const user = userEvent.setup();
    render(<Host />);
    await user.click(screen.getByRole('button', { name: 'a citation' }));
    return user;
  };
  const isWide = (pixels: number) => {
    expect(panel().style.getPropertyValue('--panel-width')).toBe(`${pixels}px`);
    expect(handle()).toHaveAttribute('aria-valuenow', String(pixels));
  };

  it('opens wide enough to read a page, and leaves room for the text beside it', async () => {
    for (const [windowWidth, wide] of [[1440, 648], [1024, 461], [2400, 760], [800, 360], [500, 284]]) {
      window.innerWidth = windowWidth;
      const { unmount } = render(<SourcePanel onClose={vi.fn()} sourceId="src:pdf/a" />);
      expect(Math.round(Number.parseFloat(panel().style.getPropertyValue('--panel-width')))).toBe(wide);
      unmount();
    }
  });

  it('keeps its width after closing, within the limits of the window', async () => {
    window.innerWidth = 1000; // the sidebar (224) and 320 of the page stay
    const user = await open();
    drag(500, 5000);
    isWide(240);
    drag(500, 400);
    isWide(340);

    await user.click(screen.getByRole('button', { name: 'Close source' }));
    await user.click(screen.getByRole('button', { name: 'a citation' }));
    isWide(340);

    drag(500, 0);
    isWide(456);
    drag(500, 510); // no dead zone on the way back
    isWide(446);
  });

  it('has no dead zone after the window got smaller, and keeps 45% of a small one', async () => {
    window.innerWidth = 1440;
    await open();
    drag(1000, 0);
    isWide(896);
    window.innerWidth = 1024;
    fireEvent(window, new Event('resize'));
    expect(handle()).toHaveAttribute('aria-valuenow', '480');
    expect(handle()).toHaveAttribute('aria-valuemax', '480');
    drag(500, 600);
    isWide(380);
    window.innerWidth = 800;
    fireEvent(window, new Event('resize'));
    drag(500, 0);
    isWide(360);
  });

  it('changes its width with the arrow keys', async () => {
    window.innerWidth = 1440;
    const user = await open();
    drag(500, 5000);
    await user.tab();
    handle().focus();
    await user.keyboard('{ArrowLeft}{ArrowLeft}');
    isWide(304);
    await user.keyboard('{ArrowRight}');
    isWide(272);
    await user.keyboard('{ArrowRight}{ArrowRight}');
    isWide(240);
    expect(handle()).toHaveAttribute('aria-valuemin', '240');
    expect(handle()).toHaveAttribute('aria-valuemax', '896');
  });

  it('goes over the whole page and back, at the width it had', async () => {
    window.innerWidth = 1440;
    const user = await open();
    drag(500, 5000);
    await user.click(screen.getByRole('button', { name: 'Full width' }));
    expect(panel()).toHaveClass('is-full-width');
    expect(screen.queryByRole('separator')).not.toBeInTheDocument();
    await user.click(screen.getByRole('button', { name: 'Side by side' }));
    expect(panel()).not.toHaveClass('is-full-width');
    isWide(240);
  });
});
