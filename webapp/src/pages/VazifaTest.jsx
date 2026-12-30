import { useEffect, useState, useCallback } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "react-toastify";
import AnswerGridInput from "../components/AnswerGridInput.jsx";
import { API, apiCall, fmtDate } from "../lib/api.js";

export default function VazifaTest() {
  const nav = useNavigate();
  const [auth, setAuth] = useState({ loading: true });
  const [screen, setScreen] = useState("list");
  const [topicInfo, setTopicInfo] = useState(null);
  const [answers, setAnswers] = useState({});
  const [confirm, setConfirm] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [result, setResult] = useState(null);
  const [leaderboard, setLeaderboard] = useState(null);
  const [topicList, setTopicList] = useState({ loading: true, items: [], message: "" });

  async function loadList() {
    setTopicList({ loading: true, items: [], message: "" });
    const r = await apiCall(`${API}/public-topics/`);
    if (r.ok) {
      setTopicList({ loading: false, items: r.data.results || [], message: r.data.message || "" });
    } else {
      setTopicList({ loading: false, items: [], message: r.data?.error || "Xatolik" });
    }
  }

  useEffect(() => {
    try {
      window.Telegram?.WebApp?.ready?.();
      window.Telegram?.WebApp?.expand?.();
    } catch {}
    (async () => {
      const r = await apiCall(`${API}/verify-initdata/`);
      if (!r.ok) {
        setAuth({ loading: false, error: r.data?.error || "Telegram orqali oching" });
        return;
      }
      setAuth({ loading: false, user: r.data });
      await loadList();
    })();
  }, []);

  async function loadTopic(id) {
    const r = await apiCall(`${API}/topic/${id}/info/`);
    if (!r.ok) {
      toast.error(r.data?.error || "Xatolik");
      return;
    }
    setTopicInfo(r.data);
    if (r.data.already_submitted) {
      openLeaderboard(id);
    } else {
      setAnswers({});
      setScreen("quiz");
    }
  }

  const handleChange = useCallback((num, val) => {
    setAnswers((prev) => {
      const next = { ...prev };
      if (val === null) delete next[num];
      else next[num] = val;
      return next;
    });
  }, []);

  async function submit() {
    if (!topicInfo) return;
    if (submitting) return;
    setSubmitting(true);
    let r;
    try {
      r = await apiCall(`${API}/submit/`, {
        topic_id: topicInfo.id,
        answers,
      });
    } catch (e) {
      r = { ok: false, status: 0, data: { error: "Xatolik. Qayta urinib ko'ring." } };
    } finally {
      setSubmitting(false);
    }
    // Tarmoq xatosida oyna ochiq qoladi — javoblar saqlanadi, "Ha, yuborish" qayta bosiladi
    if (r.status === 0) {
      toast.error(r.data?.error || "Aloqa xatosi");
      return;
    }
    setConfirm(false);
    if (r.ok) {
      setResult(r.data);
      setScreen("result");
    } else if (r.status === 409) {
      toast.error("Siz bu testni allaqachon topshirgansiz");
      openLeaderboard(topicInfo.id);
    } else {
      toast.error(r.data?.error || "Xatolik");
    }
  }

  async function openLeaderboard(id) {
    const r = await apiCall(`${API}/leaderboard/${id}/`);
    if (r.ok) {
      setLeaderboard(r.data);
      setScreen("leaderboard");
    } else {
      toast.error(r.data?.error || "Xatolik");
    }
  }

  if (auth.loading) {
    return <div className="min-h-screen flex items-center justify-center text-gray-600">Yuklanmoqda...</div>;
  }
  if (auth.error) {
    return (
      <div className="min-h-screen flex items-center justify-center p-6">
        <div className="text-center">
          <div className="text-5xl mb-3">⚠️</div>
          <h2 className="text-lg font-bold mb-2">{auth.error}</h2>
          <p className="text-sm text-gray-500">Botda /start bosib, menyudagi tugma orqali qayta oching</p>
        </div>
      </div>
    );
  }

  // LIST
  if (screen === "list") {
    return (
      <div className="min-h-screen bg-gray-50 pb-10">
        <div className="sticky top-0 z-10 bg-white border-b shadow-sm px-4 py-3 flex items-center justify-between">
          <div>
            <h1 className="font-bold text-lg">📝 Uyga vazifa</h1>
            <div className="text-xs text-gray-500">{auth.user?.full_name || `${auth.user?.first_name} ${auth.user?.last_name}`}</div>
          </div>
          <div className="flex gap-2">
            <button onClick={loadList} className="bg-gray-100 hover:bg-gray-200 text-gray-700 text-sm px-2.5 py-2 rounded-lg">🔄</button>
            <button onClick={() => nav("/vazifa-profile")} className="bg-indigo-600 hover:bg-indigo-700 text-white text-sm px-3 py-2 rounded-lg font-semibold">👤 Profil</button>
          </div>
        </div>

        <div className="max-w-3xl mx-auto p-3 space-y-2">
          {topicList.loading ? (
            <div className="text-center text-gray-500 py-10">Yuklanmoqda...</div>
          ) : topicList.items.length === 0 ? (
            <div className="text-center text-gray-500 py-16">
              <div className="text-5xl mb-2">📭</div>
              <div className="font-semibold">Faol uyga vazifalar yo'q</div>
              {topicList.message && <div className="text-sm mt-2">{topicList.message}</div>}
            </div>
          ) : (
            topicList.items.map((t) => <TopicCard key={t.id} t={t} onClick={() => loadTopic(t.id)} />)
          )}
        </div>
      </div>
    );
  }

  // QUIZ
  if (screen === "quiz" && topicInfo) {
    const answered = Object.keys(answers).filter((k) => answers[k]).length;
    const total = topicInfo.savollar_soni;
    const pct = total ? Math.round((answered / total) * 100) : 0;
    return (
      <div className="min-h-screen bg-gray-50 pb-24">
        <div className="sticky top-0 z-10 bg-white border-b shadow-sm px-4 py-3">
          <div className="flex items-center justify-between">
            <div className="min-w-0">
              <div className="font-bold text-gray-800 truncate">{topicInfo.title}</div>
              <div className="text-xs text-gray-500">{topicInfo.course} · {total} savol · kod: {topicInfo.test_code}</div>
            </div>
            <div className="text-sm font-bold text-blue-600 shrink-0 ml-2">{answered}/{total}</div>
          </div>
          <div className="h-1.5 bg-gray-200 rounded-full mt-2 overflow-hidden">
            <div className="h-full bg-blue-600 transition-all" style={{ width: `${pct}%` }} />
          </div>
        </div>
        <div className="p-3 max-w-3xl mx-auto">
          <AnswerGridInput savollarSoni={total} answers={answers} onChange={handleChange} />
        </div>
        <div className="fixed bottom-0 left-0 right-0 bg-white border-t p-3 shadow-lg">
          <div className="max-w-3xl mx-auto flex gap-2">
            <button
              onClick={() => { setScreen("list"); setTopicInfo(null); setAnswers({}); }}
              className="bg-gray-200 text-gray-700 font-semibold py-3 px-4 rounded-xl"
            >
              ←
            </button>
            <button
              onClick={() => setConfirm(true)}
              disabled={answered === 0}
              className="flex-1 bg-green-600 hover:bg-green-700 disabled:bg-gray-300 text-white font-bold py-3 rounded-xl"
            >
              ✅ Yuborish ({answered}/{total})
            </button>
          </div>
        </div>
        {confirm && (
          <div className="fixed inset-0 bg-black/50 z-50 flex items-center justify-center p-4">
            <div className="bg-white rounded-2xl p-5 max-w-sm w-full">
              <h3 className="font-bold text-lg mb-2">Yuborishni tasdiqlaysizmi?</h3>
              <p className="text-sm text-gray-600 mb-4">{answered}/{total} ta savolga javob berdingiz. O'zgartirib bo'lmaydi.</p>
              <div className="flex gap-2">
                <button onClick={() => setConfirm(false)} className="flex-1 bg-gray-200 text-gray-700 font-semibold py-2 rounded-lg">Bekor</button>
                <button onClick={submit} disabled={submitting} className="flex-1 bg-green-600 hover:bg-green-700 disabled:bg-gray-300 text-white font-bold py-2 rounded-lg">
                  {submitting ? "..." : "Ha, yuborish"}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    );
  }

  // RESULT
  if (screen === "result" && result) {
    return (
      <div className="min-h-screen bg-gradient-to-br from-green-50 to-emerald-100 p-4 flex items-center justify-center">
        <div className="w-full max-w-md bg-white rounded-3xl shadow-xl p-6">
          <div className="text-center mb-5">
            <div className="text-6xl mb-2">🎉</div>
            <h2 className="text-xl font-bold">Natijangiz tayyor</h2>
            <div className="text-sm text-gray-500 mt-1">{result.title}</div>
          </div>
          <div className="grid grid-cols-2 gap-3 mb-5">
            <Stat label="To'g'ri" value={`${result.score}/${result.savollar_soni}`} color="blue" />
            <Stat label="Foiz" value={`${result.percentage}%`} color="indigo" />
            <Stat label="Fan ball" value={result.fan} color="purple" />
            <Stat label="Ped ball" value={result.ped} color="pink" />
          </div>
          {/* Asosiy: reytingga qo'shilgan ball (har to'g'ri = 1 ball + 5 bonus).
              Pastda — attestatsiya baho (×2) va toifa ikkilamchi ko'rsatiladi. */}
          <div className="bg-gradient-to-r from-indigo-100 to-violet-100 rounded-xl p-4 text-center mb-3">
            <div className="text-xs text-gray-600 mb-1">📊 Reytingga qo'shilgan ball</div>
            <div className="text-3xl font-bold text-indigo-700">
              +{result.reyting_ball ?? (5 + (result.score || 0))}
            </div>
            <div className="text-[11px] text-gray-500 mt-1">
              5 bonus + {result.score} to'g'ri javob
            </div>
          </div>
          <div className="bg-amber-50 border border-amber-100 rounded-xl p-3 text-center mb-5">
            <div className="text-[11px] text-gray-500">
              Attestatsiya baho: <b className="text-amber-800">{result.jami_ball} ball</b>
              {" · "}Toifa: <b className="text-amber-800">{result.toifa}</b>
            </div>
          </div>
          <DetailsList details={result.details} />
          <div className="space-y-2">
            <button onClick={() => openLeaderboard(result.topic_id)} className="w-full bg-indigo-600 hover:bg-indigo-700 text-white font-bold py-3 rounded-xl">
              📊 Reyting
            </button>
            <button onClick={() => nav("/vazifa-profile")} className="w-full bg-amber-500 hover:bg-amber-600 text-white font-bold py-3 rounded-xl">
              👤 Profilim
            </button>
            <button onClick={() => { setScreen("list"); setTopicInfo(null); setAnswers({}); setResult(null); loadList(); }}
                    className="w-full bg-gray-100 hover:bg-gray-200 text-gray-700 font-semibold py-2.5 rounded-xl">
              📋 Uyga vazifa
            </button>
          </div>
        </div>
      </div>
    );
  }

  // LEADERBOARD
  if (screen === "leaderboard" && leaderboard) {
    return (
      <div className="min-h-screen bg-gray-50 pb-6">
        <div className="sticky top-0 z-10 bg-white border-b shadow-sm px-4 py-3 flex items-center justify-between">
          <div>
            <h1 className="font-bold">📊 Reyting</h1>
            <div className="text-xs text-gray-500">{leaderboard.title} · {leaderboard.savollar_soni} savol</div>
          </div>
          <button onClick={() => { setScreen("list"); setTopicInfo(null); setAnswers({}); setResult(null); setLeaderboard(null); loadList(); }}
                  className="text-sm bg-gray-100 hover:bg-gray-200 px-3 py-1.5 rounded">← Uyga vazifa</button>
        </div>
        {leaderboard.my_rank && (
          <div className="bg-blue-50 border-b border-blue-200 px-4 py-2 text-center text-sm">
            Sizning o'rningiz: <span className="font-bold text-blue-700">#{leaderboard.my_rank}</span>
          </div>
        )}
        <div className="p-3 max-w-2xl mx-auto">
          <DetailsList details={leaderboard.my_details} />
        </div>
        <div className="p-3 max-w-2xl mx-auto space-y-1.5">
          {leaderboard.results.length === 0 ? (
            <div className="text-center text-gray-500 py-10">Hali qatnashchi yo'q</div>
          ) : leaderboard.results.map((r) => (
            <div key={r.orin}
                 className={r.is_me
                   ? "bg-blue-100 border-blue-400 border-2 rounded-xl p-3 flex items-center gap-3"
                   : "bg-white border rounded-xl p-3 flex items-center gap-3"}>
              <div className={
                r.orin === 1 ? "w-9 h-9 rounded-full bg-yellow-400 text-white font-bold flex items-center justify-center text-sm"
                : r.orin === 2 ? "w-9 h-9 rounded-full bg-gray-300 text-white font-bold flex items-center justify-center text-sm"
                : r.orin === 3 ? "w-9 h-9 rounded-full bg-amber-600 text-white font-bold flex items-center justify-center text-sm"
                : "w-9 h-9 rounded-full bg-gray-100 text-gray-700 font-bold flex items-center justify-center text-sm"
              }>{r.orin}</div>
              <div className="flex-1 min-w-0">
                <div className="font-semibold truncate">
                  {r.full_name}
                  {r.is_me && <span className="ml-1 text-xs text-blue-700">(siz)</span>}
                </div>
                <div className="text-xs text-gray-500">
                  {r.grade}/{leaderboard.savollar_soni} to'g'ri
                </div>
              </div>
              <div className="text-right shrink-0">
                <div className="font-bold text-blue-700">
                  +{r.reyting_ball ?? (5 + (r.grade || 0))}
                </div>
                <div className="text-xs text-gray-500">ball</div>
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  }

  return null;
}

function DetailsList({ details }) {
  if (!Array.isArray(details) || details.length === 0) return null;
  return (
    <div className="mb-5">
      <div className="text-sm font-semibold text-gray-700 mb-2">Savollar bo'yicha natija</div>
      <div className="rounded-xl border divide-y max-h-80 overflow-y-auto bg-white">
        {details.map((d) => (
          <div key={d.num} className={`flex items-center justify-between px-3 py-1.5 text-sm ${d.ok ? "bg-green-50" : "bg-red-50"}`}>
            <span className="font-medium">{d.num}.</span>
            <span>{d.ok ? "✅" : "❌"} {d.user || "—"}</span>
            {!d.ok && <span className="text-gray-600">To'g'ri: <b>{d.correct}</b></span>}
          </div>
        ))}
      </div>
    </div>
  );
}

function Stat({ label, value, color }) {
  const map = {
    blue: "bg-blue-50 text-blue-700 border-blue-200",
    indigo: "bg-indigo-50 text-indigo-700 border-indigo-200",
    purple: "bg-purple-50 text-purple-700 border-purple-200",
    pink: "bg-pink-50 text-pink-700 border-pink-200",
  };
  return (
    <div className={`${map[color]} border rounded-xl p-3 text-center`}>
      <div className="text-xs opacity-70 mb-0.5">{label}</div>
      <div className="text-xl font-bold">{value}</div>
    </div>
  );
}

function TopicCard({ t, onClick }) {
  const sub = t.already_submitted;
  return (
    <button onClick={onClick}
            className={sub
              ? "w-full bg-white border border-gray-200 rounded-xl p-3 shadow-sm text-left hover:border-indigo-300 hover:shadow transition opacity-90"
              : "w-full bg-white border-2 border-blue-400 rounded-xl p-3 shadow-sm text-left hover:border-blue-600 hover:shadow transition"}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2 flex-wrap">
            {t.course && <span className="text-[10px] bg-purple-50 text-purple-700 px-2 py-0.5 rounded font-semibold">{t.course}</span>}
            {sub ? (
              <span className="text-[10px] bg-green-100 text-green-700 px-2 py-0.5 rounded font-semibold">
                ✅ Yechilgan · {t.my_grade}/{t.savollar_soni}
              </span>
            ) : (
              <span className="text-[10px] bg-blue-100 text-blue-700 px-2 py-0.5 rounded font-semibold">🆕 Yangi</span>
            )}
          </div>
          <div className="font-bold text-gray-800 mt-1 truncate">{t.title}</div>
          <div className="text-xs text-gray-500 mt-0.5 flex gap-2 flex-wrap">
            <span>📋 {t.savollar_soni} savol</span>
            {t.deadline && <span>· 📅 {fmtDate(t.deadline)}</span>}
            {t.created_at && <span>· {fmtDate(t.created_at)}</span>}
          </div>
        </div>
        <div className="shrink-0 text-xl text-gray-400">→</div>
      </div>
    </button>
  );
}
