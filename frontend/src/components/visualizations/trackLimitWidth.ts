/**
 * A track's width in steps of 100 px, for the row limits its requests ask for: a width that
 * changes by a few pixels (a resize in progress, the first measurement) then asks for the same
 * rows, so the request is not sent again. Drawing uses the precise width.
 */
export const quantiseTrackLimitWidth = (width: number): number => Math.max(Math.round(width / 100) * 100, 100);
