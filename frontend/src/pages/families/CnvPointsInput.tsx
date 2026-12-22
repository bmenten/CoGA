import { useState } from 'react';
import { cnvPointsInRange, type CnvCriterionDef } from '../../lib/cnvAcmg';

interface CnvPointsInputProps {
  def: CnvCriterionDef;
  points: number;
  title: string;
  onCommit: (points: number) => void;
}

/**
 * The points field of one CNV criterion. While it is being edited it shows the text as typed:
 * a half-typed value ("0" on the way to 0.60, "-" on the way to -0.30) is not the value yet,
 * and a field that put it in range at every key would record another number than the one
 * typed. Each number it can read is recorded within the criterion's range, to two decimals.
 * A text it cannot read, an emptied field among them, records the points the field held when
 * the edit began: emptying a field key by key passes a "0" that is not the evaluator's value.
 * On leaving, the field shows what was recorded.
 */
export default function CnvPointsInput({ def, points, title, onCommit }: CnvPointsInputProps) {
  // The text being typed, and the points the field held when the edit began.
  const [edit, setEdit] = useState<{ text: string; before: number } | null>(null);
  return (
    <input
      className="cnv-points-input"
      type="number"
      step={0.05}
      min={def.minPoints}
      max={def.maxPoints}
      value={edit?.text ?? points}
      disabled={def.minPoints === def.maxPoints}
      title={title}
      onChange={(event) => {
        const text = event.target.value;
        const before = edit?.before ?? points;
        setEdit({ text, before });
        onCommit(text.trim() === '' ? before : cnvPointsInRange(def, Number(text)));
      }}
      onBlur={() => setEdit(null)}
    />
  );
}
