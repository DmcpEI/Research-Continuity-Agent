import { readFromStorage, saveToStorage } from '../../storage';

/** The point of the paper in the middle of the view: a page from 0, and how far down and across it, in
 * fractions. At the very top it is the top that stays. */
export type Spot = { page: number; down: number; across: number; isTop: boolean };

const keyOf = (sourceId: string) => `rca.read-at.${sourceId}`;

/** In this browser only: where one stopped reading is not worth a place in the library. */
export const keepSpot = (sourceId: string, spot: Spot) => saveToStorage(keyOf(sourceId), JSON.stringify(spot));

export const forgetSpot = (sourceId: string) => saveToStorage(keyOf(sourceId), 'null');

export function keptSpot(sourceId: string): Spot | null {
  try {
    const { page, down, across, isTop } = JSON.parse(readFromStorage(keyOf(sourceId)) ?? 'null') ?? {};
    return [page, down, across].every(Number.isFinite) ? { page, down, across, isTop: isTop === true } : null;
  } catch {
    return null; // not written by this version
  }
}
