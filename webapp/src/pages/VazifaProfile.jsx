import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { API, apiCall, fmtDate } from "../lib/api.js";

export default function VazifaProfile() {
  const nav = useNavigate();
  const [state, setState] = useState({ loading: true });

  useEffect(() => {
    try {
      window.Telegram?.WebApp?.ready?.();
      window.Telegram?.WebApp?.expand?.();
    } catch {}
    (async () => {
      const r = await apiCall(`${API}/profile/`);
      if (!r.ok) {
        setState({ loading: false, error: r.data?.error || "Xatolik" });
        return;
      }
      setState({ loading: false, data: r.data });
    })();
  }, []);

  const [editing, setEditing] = useState(false);

  if (state.loading) return <div className="min-h-screen flex items-center justify-center text-gray-600">Yuklanmoqda...</div>;
  if (state.error) return (
    <div className="min-h-screen flex items-center justify-center p-6 text-center">
      <div>
        <div className="text-5xl mb-3">⚠️</div>
        <p>{state.error}</p>
      </div>
    </div>
  );

  const d = state.data;
  const o = d.overview;

  return (
    <div className="min-h-screen bg-gray-50 pb-10">
      <div className="sticky top-0 z-10 bg-white border-b shadow-sm px-4 py-3 flex items-center justify-between">
        <div>
          <h1 className="font-bold text-lg">👤 Profil</h1>
          <div className="text-xs text-gray-500">
            {d.user?.full_name}
            {d.user?.viloyat && <span className="ml-1">· {d.user.viloyat}</span>}
          </div>
        </div>
        <div className="flex gap-2">
          {d.user && (
            <button onClick={() => setEditing(true)}
                    className="text-sm bg-gray-100 hover:bg-gray-200 text-gray-800 px-3 py-1.5 rounded-lg">✏️ Tahrirlash</button>
          )}
          <button onClick={() => nav("/vazifa-test")}
                  className="text-sm bg-blue-600 hover:bg-blue-700 text-white px-3 py-1.5 rounded-lg">📝 Uyga vazifa</button>
        </div>
      </div>

      {editing && d.user && (
        <EditModal user={d.user} onClose={() => setEditing(false)}
                   onSaved={(u) => { setState({ loading: false, data: { ...d, user: u } }); setEditing(false); }} />
      )}

      {!d.has_profile || o.jami_testlar === 0 ? (
        <div className="p-10 text-center">
          <div className="text-6xl mb-3">📊</div>
          <h2 className="font-bold text-lg mb-2">Hali testlar yo'q</h2>
          <p className="text-gray-500 text-sm mb-5">Birinchi testingizni yechgach, bu yerda statistika paydo bo'ladi.</p>
          <button onClick={() => nav("/vazifa-test")}
                  className="bg-blue-600 hover:bg-blue-700 text-white font-semibold py-2.5 px-5 rounded-xl">
            Test yechishga o'tish →
          </button>
        </div>
      ) : (
        <div className="max-w-3xl mx-auto p-3 space-y-4">
          <section className="grid grid-cols-2 sm:grid-cols-3 gap-2">
            <StatCard icon="📝" label="Jami testlar" value={o.jami_testlar} color="blue" />
            <StatCard icon="📊" label="O'rtacha" value={o.ortacha_ball} sub={`${o.ortacha_foiz}%`} color="indigo" />
            <StatCard icon="🏆" label="Eng yuqori" value={o.max_ball} color="emerald" />
            <StatCard icon="💯" label="Max jami" value={o.max_jami_ball} color="purple" />
            <StatCard icon="✅" label="To'g'ri jami" value={o.jami_togri_javob} color="amber" />
            <StatCard icon="🎖" label="Toifa" value={o.hozirgi_toifa} isText color="pink" />
          </section>

          {(d.insight || d.trend_text) && (
            <section className="space-y-2">
              {d.trend_text && (
                <div className={d.trend_delta > 1 ? "bg-green-50 border-l-4 border-green-500 p-3 rounded text-sm text-green-800"
                             : d.trend_delta < -1 ? "bg-red-50 border-l-4 border-red-500 p-3 rounded text-sm text-red-800"
                             : "bg-blue-50 border-l-4 border-blue-500 p-3 rounded text-sm text-blue-800"}>
                  {d.trend_text}
                </div>
              )}
              {d.insight && <div className="bg-amber-50 border-l-4 border-amber-500 p-3 rounded text-sm text-amber-900">{d.insight}</div>}
            </section>
          )}

          <Section title="📈 Dinamika" subtitle="Oxirgi testlar bo'yicha ball o'zgarishi">
            {d.chart.length < 2 ? <Empty text="Grafik uchun kamida 2 ta test kerak" /> : <LineChart data={d.chart} />}
          </Section>

          <Section title="🎯 Fan vs Ped" subtitle="Fan (1–35) va Ped (36–50) ballari">
            {d.fan_ped.length === 0 ? <Empty text="Ma'lumot yo'q" /> : <FanPedChart data={d.fan_ped} />}
          </Section>

          <Section title="🗓 Haftalik aktivlik" subtitle="Oxirgi 8 hafta">
            <WeeklyBars data={d.weekly_activity} />
          </Section>

          {d.toifa_distribution.length > 0 && (
            <Section title="📊 Toifa taqsimoti">
              <ToifaBars data={d.toifa_distribution} />
            </Section>
          )}

          <Section title="🎖 Yutuqlar" subtitle={`${d.achievements.filter(a => a.unlocked).length}/${d.achievements.length} ochilgan`}>
            <div className="grid grid-cols-3 sm:grid-cols-4 gap-2">
              {d.achievements.map((a) => <Ach key={a.id} a={a} />)}
            </div>
          </Section>

          <Section title="📜 Uyga vazifa tarixi" subtitle="Javoblarni ko'rish uchun mavzu ustiga bosing">
            <HistoryTable rows={d.history} />
          </Section>
        </div>
      )}
    </div>
  );
}

function EditModal({ user, onClose, onSaved }) {
  const [f, setF] = useState({
    full_name: user.full_name || "", phone: user.phone || "",
    viloyat: user.viloyat || "", tuman: user.tuman || "",
  });
  const [saving, setSaving] = useState(false);
  const [err, setErr] = useState("");
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });

  async function save(e) {
    e.preventDefault();
    setSaving(true); setErr("");
    const r = await apiCall(`${API}/profile/update/`, f);
    setSaving(false);
    if (!r.ok) { setErr(r.data?.error || "Saqlashda xatolik"); return; }
    onSaved(r.data.user);
  }

  const input = "w-full border border-gray-300 rounded-lg px-3 py-2 text-sm";
  return (
    <div className="fixed inset-0 z-20 bg-black/40 flex items-end sm:items-center justify-center" onClick={onClose}>
      <form onSubmit={save} onClick={(e) => e.stopPropagation()}
            className="bg-white w-full max-w-md rounded-t-2xl sm:rounded-2xl p-4 space-y-3">
        <h3 className="font-bold text-lg">✏️ Ma'lumotlarni tahrirlash</h3>
        <label className="block text-xs text-gray-500">F.I.Sh
          <input className={input} value={f.full_name} onChange={set("full_name")} required minLength={3} maxLength={100} />
        </label>
        <label className="block text-xs text-gray-500">Telefon
          <input className={input} value={f.phone} onChange={set("phone")} inputMode="tel" maxLength={20} placeholder="+998901234567" />
        </label>
        <div className="grid grid-cols-2 gap-2">
          <label className="block text-xs text-gray-500">Viloyat
            <input className={input} value={f.viloyat} onChange={set("viloyat")} maxLength={100} />
          </label>
          <label className="block text-xs text-gray-500">Tuman
            <input className={input} value={f.tuman} onChange={set("tuman")} maxLength={100} />
          </label>
        </div>
        {err && <div className="text-sm text-red-600">❌ {err}</div>}
        <div className="flex gap-2">
          <button type="button" onClick={onClose} className="flex-1 bg-gray-100 py-2.5 rounded-xl text-sm font-semibold">Bekor</button>
          <button type="submit" disabled={saving} className="flex-1 bg-blue-600 text-white py-2.5 rounded-xl text-sm font-semibold disabled:opacity-60">
            {saving ? "Saqlanmoqda…" : "Saqlash"}
          </button>
        </div>
      </form>
    </div>
  );
}

function Section({ title, subtitle, children }) {
  return (
    <section className="bg-white rounded-2xl border border-gray-200 shadow-sm p-3">
      <div className="mb-2 px-1">
        <h3 className="font-bold text-gray-800">{title}</h3>
        {subtitle && <div className="text-xs text-gray-500">{subtitle}</div>}
      </div>
      {children}
    </section>
  );
}

function Empty({ text }) {
  return <div className="text-center text-gray-400 py-6 text-sm">{text}</div>;
}

function StatCard({ icon, label, value, sub, color = "blue", isText = false }) {
  const map = {
    blue: "from-blue-50 to-blue-100 border-blue-200 text-blue-900",
    indigo: "from-indigo-50 to-indigo-100 border-indigo-200 text-indigo-900",
    emerald: "from-emerald-50 to-emerald-100 border-emerald-200 text-emerald-900",
    amber: "from-amber-50 to-amber-100 border-amber-200 text-amber-900",
    purple: "from-purple-50 to-purple-100 border-purple-200 text-purple-900",
    pink: "from-pink-50 to-pink-100 border-pink-200 text-pink-900",
  };
  return (
    <div className={`bg-gradient-to-br ${map[color]} border rounded-xl p-3 text-center`}>
      <div className="text-xs opacity-70 mb-0.5">
        <span className="mr-1">{icon}</span>{label}
      </div>
      <div className={isText ? "text-base font-bold" : "text-2xl font-bold"}>{value}</div>
      {sub && <div className="text-xs opacity-70 mt-0.5">{sub}</div>}
    </div>
  );
}

function LineChart({ data }) {
  const W = 560, H = 180, padL = 32, padR = 10, padT = 12, padB = 28;
  const chartW = W - padL - padR, chartH = H - padT - padB;
  const scores = data.map((d) => d.score);
  const maxY = Math.max(50, Math.ceil(Math.max(...scores) / 10) * 10);
  const xStep = data.length > 1 ? chartW / (data.length - 1) : 0;
  const yScale = (v) => padT + chartH - (v / maxY) * chartH;
  const points = data.map((d, i) => `${padL + i * xStep},${yScale(d.score)}`).join(" ");
  const areaPath = `M ${padL},${padT + chartH} L ${points.split(" ").join(" L ")} L ${padL + (data.length - 1) * xStep},${padT + chartH} Z`;
  const ySteps = [0, maxY / 2, maxY];
  return (
    <div className="w-full overflow-x-auto">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full min-w-[320px]" preserveAspectRatio="none">
        {ySteps.map((y) => (
          <g key={y}>
            <line x1={padL} y1={yScale(y)} x2={W - padR} y2={yScale(y)} stroke="#e5e7eb" strokeDasharray="3,3" />
            <text x={padL - 4} y={yScale(y) + 3} textAnchor="end" fontSize="9" fill="#9ca3af">{y}</text>
          </g>
        ))}
        <path d={areaPath} fill="url(#g1)" opacity="0.4" />
        <defs>
          <linearGradient id="g1" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#3b82f6" stopOpacity="0.5" />
            <stop offset="100%" stopColor="#3b82f6" stopOpacity="0" />
          </linearGradient>
        </defs>
        <polyline fill="none" stroke="#2563eb" strokeWidth="2" points={points} />
        {data.map((d, i) => {
          const cx = padL + i * xStep;
          const cy = yScale(d.score);
          const color = d.delta == null ? "#2563eb" : d.delta > 0 ? "#10b981" : d.delta < 0 ? "#ef4444" : "#6b7280";
          return (
            <g key={i}>
              <circle cx={cx} cy={cy} r="3.5" fill={color} stroke="white" strokeWidth="1.5" />
              {i === data.length - 1 && (
                <text x={cx} y={cy - 8} textAnchor="middle" fontSize="10" fontWeight="bold" fill="#1f2937">{d.score}</text>
              )}
            </g>
          );
        })}
      </svg>
      <div className="flex gap-3 text-xs text-gray-500 justify-center mt-1">
        <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-green-500" /> O'sgan</span>
        <span className="flex items-center gap-1"><span className="w-2 h-2 rounded-full bg-red-500" /> Pasaygan</span>
      </div>
    </div>
  );
}

function FanPedChart({ data }) {
  const maxVal = Math.max(70, ...data.map((d) => Math.max(d.fan, d.ped)));
  return (
    <div className="space-y-2">
      {data.map((d, i) => (
        <div key={i} className="text-xs">
          <div className="flex justify-between mb-0.5">
            <span className="font-semibold text-gray-700 truncate max-w-[60%]">{d.label}</span>
            <span className="text-gray-500">
              Fan: <b className="text-blue-700">{d.fan}</b> · Ped: <b className="text-purple-700">{d.ped}</b> · Jami: <b>{d.jami_ball}</b>
            </span>
          </div>
          <div className="flex h-5 bg-gray-100 rounded overflow-hidden">
            <div className="bg-blue-500 flex items-center justify-center text-white text-[10px] font-semibold" style={{ width: `${(d.fan / maxVal) * 100}%` }}>{d.fan > 0 && d.fan}</div>
            <div className="bg-purple-500 flex items-center justify-center text-white text-[10px] font-semibold" style={{ width: `${(d.ped / maxVal) * 100}%` }}>{d.ped > 0 && d.ped}</div>
          </div>
        </div>
      ))}
      <div className="flex gap-3 text-xs text-gray-500 justify-center pt-1">
        <span className="flex items-center gap-1"><span className="w-3 h-2 bg-blue-500 rounded-sm" /> Fan (1–35)</span>
        <span className="flex items-center gap-1"><span className="w-3 h-2 bg-purple-500 rounded-sm" /> Ped (36–50)</span>
      </div>
    </div>
  );
}

function WeeklyBars({ data }) {
  const maxC = Math.max(1, ...data.map((d) => d.count));
  return (
    <div className="flex items-end justify-between gap-1 h-24">
      {data.map((w) => (
        <div key={w.week_start} className="flex-1 flex flex-col items-center gap-0.5">
          <div className="text-[10px] font-bold text-gray-700">{w.count || ""}</div>
          <div className={w.count > 0 ? "w-full bg-gradient-to-t from-blue-600 to-blue-400 rounded-t" : "w-full bg-gray-200 rounded-t"}
               style={{ height: `${(w.count / maxC) * 70 + 4}%`, minHeight: "4px" }} />
          <div className="text-[9px] text-gray-500">{w.label}</div>
        </div>
      ))}
    </div>
  );
}

function ToifaBars({ data }) {
  const colors = {
    "Oliy +70%": "bg-emerald-500", Oliy: "bg-blue-500", "1-Toifa": "bg-indigo-500",
    "2-Toifa": "bg-amber-500", "—": "bg-gray-400",
  };
  return (
    <div className="space-y-1.5">
      {data.map((t) => (
        <div key={t.toifa} className="text-xs">
          <div className="flex justify-between mb-0.5">
            <span className="font-semibold">{t.toifa}</span>
            <span className="text-gray-500">{t.count} ta ({t.percent}%)</span>
          </div>
          <div className="h-2.5 bg-gray-100 rounded overflow-hidden">
            <div className={`h-full ${colors[t.toifa] || "bg-gray-500"}`} style={{ width: `${t.percent}%` }} />
          </div>
        </div>
      ))}
    </div>
  );
}

function Ach({ a }) {
  const pct = a.target && a.progress != null ? Math.min(100, (a.progress / a.target) * 100) : null;
  return (
    <div className={a.unlocked
      ? "bg-gradient-to-br from-yellow-50 to-amber-100 border border-amber-300 rounded-xl p-2 text-center"
      : "bg-gray-50 border border-gray-200 rounded-xl p-2 text-center opacity-60"}
      title={a.desc}>
      <div className={a.unlocked ? "text-2xl" : "text-2xl grayscale"}>{a.icon}</div>
      <div className="text-[10px] font-bold text-gray-800 leading-tight mt-0.5">{a.title}</div>
      {pct != null && !a.unlocked && (
        <div className="mt-1">
          <div className="h-1 bg-gray-200 rounded overflow-hidden">
            <div className="h-full bg-blue-500" style={{ width: `${pct}%` }} />
          </div>
          <div className="text-[9px] text-gray-500 mt-0.5">{a.progress}/{a.target}</div>
        </div>
      )}
    </div>
  );
}

function HistoryTable({ rows }) {
  const [limit, setLimit] = useState(20);
  const [open, setOpen] = useState(null);
  if (!rows || rows.length === 0) return <Empty text="Tarix bo'sh" />;
  return (
    <div className="overflow-x-auto -mx-3 px-3">
      <table className="w-full text-xs">
        <thead>
          <tr className="text-gray-500 border-b">
            <th className="text-left py-2 px-1">Mavzu</th>
            <th className="text-center py-2 px-1">Ball</th>
            <th className="text-center py-2 px-1">Jami</th>
            <th className="text-center py-2 px-1">Toifa</th>
            <th className="text-right py-2 px-1">Sana</th>
          </tr>
        </thead>
        <tbody>
          {rows.slice(0, limit).map((r, i) => (
            <tr key={i} onClick={() => setOpen(r)}
                className="border-b last:border-0 hover:bg-gray-50 active:bg-blue-50 cursor-pointer">
              <td className="py-1.5 px-1">
                <div className="font-semibold truncate max-w-[140px]">{r.title}</div>
                {r.course && <div className="text-gray-500 text-[10px]">{r.course}</div>}
                <div className="text-blue-600 text-[10px] font-semibold">Javoblarni ko'rish ›</div>
              </td>
              <td className="text-center py-1.5 px-1 font-semibold">
                {r.score}/{r.savollar_soni}
                <div className="text-[10px] text-gray-500">{r.percentage}%</div>
              </td>
              <td className="text-center py-1.5 px-1 font-bold text-blue-700">{r.jami_ball}</td>
              <td className="text-center py-1.5 px-1">
                <span className="text-[10px] bg-blue-50 text-blue-700 px-1.5 py-0.5 rounded">{r.toifa}</span>
              </td>
              <td className="text-right py-1.5 px-1 text-gray-500 text-[10px]">{fmtDate(r.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {rows.length > limit && (
        <button onClick={() => setLimit(limit + 20)}
                className="w-full mt-2 bg-gray-100 hover:bg-gray-200 text-gray-700 text-sm py-2 rounded-lg">
          Yana ko'rsatish ({rows.length - limit})
        </button>
      )}
      {open && <AnswersModal row={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function AnswersModal({ row, onClose }) {
  const [state, setState] = useState({ loading: true });
  const [onlyWrong, setOnlyWrong] = useState(false);

  useEffect(() => {
    (async () => {
      const r = await apiCall(`${API}/leaderboard/${row.topic_id}/`);
      if (!r.ok) setState({ loading: false, error: r.data?.error || "Xatolik" });
      else setState({ loading: false, data: r.data });
    })();
  }, [row.topic_id]);

  const all = state.data?.my_details || [];
  const wrong = all.filter((d) => !d.ok);
  const list = onlyWrong ? wrong : all;

  return (
    <div className="fixed inset-0 z-20 bg-black/40 flex items-end sm:items-center justify-center" onClick={onClose}>
      <div onClick={(e) => e.stopPropagation()}
           className="bg-white w-full max-w-md max-h-[85vh] flex flex-col rounded-t-2xl sm:rounded-2xl p-4">
        <div className="flex items-start justify-between gap-2 mb-3">
          <div>
            <h3 className="font-bold text-base">{row.title}</h3>
            <div className="text-xs text-gray-500">{row.score}/{row.savollar_soni} to'g'ri</div>
          </div>
          <button onClick={onClose} className="text-sm bg-gray-100 hover:bg-gray-200 px-3 py-1.5 rounded-lg">✕</button>
        </div>
        {state.loading ? (
          <div className="py-8 text-center text-gray-500 text-sm">Yuklanmoqda...</div>
        ) : state.error ? (
          <div className="py-8 text-center text-sm">⚠️ {state.error}</div>
        ) : !state.data.details_open ? (
          <div className="py-8 text-center text-gray-500 text-sm">🔒 Javoblar hali ochilmagan</div>
        ) : all.length === 0 ? (
          <Empty text="Javoblar topilmadi" />
        ) : (
          <>
            <div className="grid grid-cols-2 gap-2 mb-2">
              {[[false, `Hammasi (${all.length})`], [true, `Faqat xatolar (${wrong.length})`]].map(([val, label]) => (
                <button key={label} onClick={() => setOnlyWrong(val)}
                        className={`text-sm py-2 rounded-lg ${onlyWrong === val ? "bg-blue-600 text-white font-semibold" : "bg-gray-100 text-gray-700"}`}>
                  {label}
                </button>
              ))}
            </div>
            <div className="overflow-y-auto rounded-xl border divide-y">
              {list.length === 0 ? (
                <div className="py-6 text-center text-sm text-gray-600">🎉 Xato yo'q</div>
              ) : list.map((d) => (
                <div key={d.num} className={`flex items-center justify-between px-3 py-2 text-sm ${d.ok ? "bg-green-50" : "bg-red-50"}`}>
                  <span className="font-medium w-8">{d.num}.</span>
                  <span>{d.ok ? "✅" : "❌"} {d.user || "—"}</span>
                  <span className="text-gray-600 w-24 text-right">{!d.ok && <>To'g'ri: <b>{d.correct}</b></>}</span>
                </div>
              ))}
            </div>
          </>
        )}
      </div>
    </div>
  );
}
