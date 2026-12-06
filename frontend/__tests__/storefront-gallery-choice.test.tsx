import { act, fireEvent, render, screen } from '@testing-library/react';
import { startTransition, useState } from 'react';

import { CrossfadeStage, type StagePicture } from '@/app/components/v4/CrossfadeStage';

/**
 * fix/storefront-gallery-choice — the picture the buyer chose stays on the stage.
 *
 * Reproduced on the CI recipe (e2e «catálogo visual» C, about one run in ten): right after the page loads, the buyer
 * taps thumbnail 2; the stage adds its layer (`[foto 1, foto 2]`), and a moment later shows only picture 1 again for
 * good, while the thumbnail still says 2. The render logs showed why: the stage kept WHICH picture it had seen and
 * its LAYERS in separate states, and added the new layer with an update made during render. When the layers had a
 * lower-priority update still pending (picture 1's `onLoad`, a transition, after hydration), React rebased that
 * queue later and the render-phase addition was lost — while «seen» had moved on, so nothing ever added it back.
 */

const ONE: StagePicture = { url: '/api/storefront/images/aaaa1111', alt_text: 'Foto 1' };
const TWO: StagePicture = { url: '/api/storefront/images/bbbb2222', alt_text: 'Foto 2' };

function Harness() {
  const [picture, setPicture] = useState(ONE);
  return (
    <>
      <button type="button" onClick={() => setPicture(TWO)}>foto 2</button>
      <div data-testid="stage" style={{ position: 'relative' }}>
        <CrossfadeStage picture={picture} alt="Equipo" sizes="100vw" finishKey="colour:3" />
      </div>
    </>
  );
}

const stageSources = () => Array.from(screen.getByTestId('stage').querySelectorAll('img'))
  .map((img) => decodeURIComponent(img.getAttribute('src') ?? ''));

/** The longest wait for the incoming picture, then the fade: two timers, each scheduled after the previous commit. */
function settle() {
  act(() => { jest.advanceTimersByTime(2000); });
  act(() => { jest.advanceTimersByTime(2000); });
}

beforeEach(() => jest.useFakeTimers());
afterEach(() => jest.useRealTimers());

it('a choice made while the stage still has a pending low-priority update is never lost', () => {
  render(<Harness />);
  const first = screen.getByTestId('stage').querySelector('img') as HTMLImageElement;
  act(() => {
    // Picture 1 reports its load at low priority (as after hydration)…
    startTransition(() => { fireEvent.load(first); });
    // …and the buyer taps thumbnail 2 before React processed it.
    fireEvent.click(screen.getByRole('button', { name: 'foto 2' }));
  });
  settle();                                           // the incoming picture is shown, the old one leaves

  const sources = stageSources();
  expect(sources[sources.length - 1]).toContain(TWO.url);
  expect(sources.join(' ')).not.toContain(ONE.url);
});

it('the ordinary path still cross-fades to the chosen picture', () => {
  render(<Harness />);
  fireEvent.click(screen.getByRole('button', { name: 'foto 2' }));
  expect(stageSources()).toHaveLength(2);                 // the old one stays under the incoming one
  settle();
  expect(stageSources()).toEqual([expect.stringContaining(TWO.url)]);
});
