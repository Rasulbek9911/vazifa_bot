import { memo } from "react";
const OPTIONS = ["a", "b", "c", "d"];

function AnswerGridInput({ savollarSoni, answers, onChange, readOnly = false }) {
  const total = Number(savollarSoni) || 0;
  const items = [];
  for (let i = 1; i <= total; i++) items.push(i);
  const btn = "flex-1 py-1.5 text-xs sm:text-sm font-semibold rounded border transition-colors select-none";

  function style(num, opt) {
    const picked = answers?.[num] === opt;
    if (picked) return `${btn} bg-blue-600 text-white border-blue-700 shadow-sm`;
    return `${btn} bg-white text-gray-700 border-gray-300 hover:bg-blue-50 active:bg-blue-100`;
  }

  function click(num, opt) {
    if (readOnly) return;
    const curr = answers?.[num];
    onChange(num, curr === opt ? null : opt);
  }

  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 gap-2">
      {items.map((num) => (
        <div key={num} className="flex items-center gap-2 bg-gray-50 rounded-lg p-2 border border-gray-200">
          <div className="w-7 text-center text-sm font-bold text-gray-700 shrink-0">{num}</div>
          <div className="flex gap-1 flex-1 min-w-0">
            {OPTIONS.map((opt) => (
              <button
                key={opt}
                type="button"
                onClick={() => click(num, opt)}
                disabled={readOnly}
                className={style(num, opt)}
              >
                {opt.toUpperCase()}
              </button>
            ))}
          </div>
        </div>
      ))}
    </div>
  );
}

export default memo(AnswerGridInput);
