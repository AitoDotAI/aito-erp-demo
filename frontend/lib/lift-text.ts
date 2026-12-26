/** A lift as text. No imports, so it is tested without a browser. The same rule as in the e-commerce demo. */

/** Below this a lift is shown with two significant digits: "0.0052", never "0.0". */
const SMALL = 0.05;

export function liftText(lift: number, decimals: number): string {
  if (!(lift > 0 && lift < SMALL)) return lift.toFixed(decimals);
  return lift.toFixed(Math.min(100, 1 - Math.floor(Math.log10(lift))));
}
