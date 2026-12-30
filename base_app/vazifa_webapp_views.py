"""Vazifa Bot WebApp API — faqat test yechish va profile.

Telegram WebApp'da ishlaydi. Har request initData HMAC bilan tekshiriladi.
"""
import os
import hmac
import hashlib
import json
import time as _time
from urllib.parse import parse_qsl
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.shortcuts import get_object_or_404
from django.views.decorators.csrf import csrf_exempt
from django.utils.decorators import method_decorator
from rest_framework import status as drf_status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.permissions import AllowAny

from .models import (
    Topic, Task, Student, Course, Group, CourseMembership,
)


# ────────────────── initData HMAC ──────────────────
def _verify_initdata(init_data: str, bot_token: str):
    try:
        pairs = parse_qsl(init_data, keep_blank_values=True)
    except Exception:
        return None
    parsed = {k: v for k, v in pairs}
    received_hash = parsed.pop("hash", None)
    if not received_hash:
        return None
    data_check_string = "\n".join(
        f"{k}={parsed[k]}" for k in sorted(parsed.keys())
    )
    secret_key = hmac.new(
        b"WebAppData", bot_token.encode(), hashlib.sha256
    ).digest()
    calc_hash = hmac.new(
        secret_key, data_check_string.encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(calc_hash, str(received_hash)):
        return None
    try:
        auth_date = int(parsed.get("auth_date", 0))
    except Exception:
        return None
    if abs(_time.time() - auth_date) > 86400:
        return None
    if "user" in parsed:
        try:
            parsed["user"] = json.loads(parsed["user"])
        except Exception:
            return None
    return parsed


def _admin_ids() -> set:
    raw = os.environ.get("ADMINS", "")
    ids = set()
    for p in raw.replace(";", ",").split(","):
        p = p.strip()
        if p.isdigit():
            ids.add(int(p))
    return ids


def _verify_link_token(token: str, bot_token: str):
    """Reply-keyboard WebApp tugmalari initData bermaydi, shuning uchun bot
    URL'ga "<telegram_id>.<sig>" token qo'shadi (sig = HMAC(bot_token, id))."""
    try:
        tid, sig = str(token).split(".", 1)
        int(tid)
    except Exception:
        return None
    expected = hmac.new(
        bot_token.encode(), f"vazifa-webapp:{tid}".encode(), hashlib.sha256
    ).hexdigest()
    if not hmac.compare_digest(expected, sig):
        return None
    return {"user": {"id": int(tid)}}


def _verify(request):
    bot_token = os.environ.get("BOT_TOKEN", "").strip()
    if not bot_token:
        return None, Response({"error": "BOT_TOKEN sozlanmagan"}, status=500)
    data = request.data if hasattr(request, "data") else {}
    init_data = (
        data.get("init_data")
    ) or request.META.get("HTTP_X_TELEGRAM_INITDATA", "") or request.GET.get("init_data", "")
    link_token = data.get("link_token") or request.META.get("HTTP_X_VAZIFA_TOKEN", "")
    if init_data:
        verified = _verify_initdata(init_data, bot_token)
    elif link_token:
        verified = _verify_link_token(link_token, bot_token)
    else:
        return None, Response({"error": "init_data yo'q"}, status=401)
    if not verified:
        return None, Response({"error": "Imzo noto'g'ri"}, status=401)
    u = verified.get("user") or {}
    try:
        telegram_id = int(u.get("id"))
    except Exception:
        return None, Response({"error": "telegram_id yo'q"}, status=400)
    verified["telegram_id"] = telegram_id
    verified["is_admin"] = telegram_id in _admin_ids()
    return verified, None


# ────────────────── Helper funksiyalar ──────────────────
def _get_student(telegram_id):
    return Student.objects.filter(telegram_id=str(telegram_id)).first()


def _student_course_ids(student) -> set:
    """Studentning faol kurslari."""
    ids = set()
    for g in student.groups.filter(course__is_active=True).select_related("course"):
        if g.course_id:
            ids.add(g.course_id)
    # CourseMembership orqali ham
    for cm in CourseMembership.objects.filter(
        student=student, status="active", course__is_active=True
    ):
        ids.add(cm.course_id)
    return ids


def _parse_answer_string(s: str) -> dict:
    """"1a2b3c" → {"1":"a","2":"b","3":"c"}. Shuningdek "x" ni ham qo'llaydi."""
    import re
    if not s:
        return {}
    s = s.strip().lower()
    # Raqamsiz format ("abc") — botdagi kabi tartib bo'yicha: 1a 2b 3c
    if re.fullmatch(r"[a-z]+", s):
        return {str(i): ch for i, ch in enumerate(s, start=1)}
    pattern = r"(\d+)([a-dx]+)"
    result = {}
    for num, ans in re.findall(pattern, s):
        if "x" in ans:
            result[num] = "x"
        elif len(ans) == 1:
            result[num] = ans
        else:
            result[num] = list(ans)
    return result


def _answers_to_string(d: dict) -> str:
    """{"1":"a","2":"b"} → "1a2b". Faqat A/B/C/D saqlanadi."""
    parts = []
    for k in sorted(d.keys(), key=lambda x: int(x) if str(x).isdigit() else 0):
        v = d[k]
        if isinstance(v, str) and v in {"a", "b", "c", "d"}:
            parts.append(f"{k}{v}")
    return "".join(parts)


def _check_score(user_answers: dict, correct_answers: dict):
    """Returns (score, total, fan, ped). 1-35=Fan (×2), 36-end=Ped (×2)."""
    score = 0
    fan = 0
    ped = 0
    total = len(correct_answers)
    for num_str, correct in correct_answers.items():
        try:
            num = int(num_str)
        except Exception:
            continue
        user_ans = user_answers.get(str(num_str))
        if correct == "x":
            is_correct = bool(user_ans)
        elif isinstance(correct, list):
            is_correct = user_ans in [c.lower() for c in correct]
        else:
            is_correct = user_ans == str(correct).lower()
        if is_correct:
            score += 1
            if num <= 35:
                fan += 2
            else:
                ped += 2
    return score, total, fan, ped


# Markaziy reyting (matematikapro.uz) vazifa_bot test uchun bonus balli (§12.2).
# Har to'g'ri javob +1, ustiga shu bonus qo'shiladi.
REYTING_TEST_BONUS = 5


def _get_toifa(jami_ball: int) -> str:
    if jami_ball >= 86:
        return "Oliy +70%"
    elif jami_ball >= 80:
        return "Oliy"
    elif jami_ball >= 70:
        return "1-Toifa"
    elif jami_ball >= 60:
        return "2-Toifa"
    return "—"


def _build_details(correct_dict: dict, user_answers: dict) -> list:
    """Har bir savol uchun to'g'ri/noto'g'ri ro'yxati."""
    details = []
    for num_str in sorted(correct_dict.keys(), key=lambda x: int(x)):
        correct = correct_dict[num_str]
        user_ans = user_answers.get(num_str, "")
        if correct == "x":
            is_c = bool(user_ans)
            correct_show = "har qanday"
        elif isinstance(correct, list):
            is_c = user_ans in correct
            correct_show = "/".join([c.upper() for c in correct])
        else:
            is_c = user_ans == correct
            correct_show = correct.upper() if correct else ""
        details.append({
            "num": int(num_str),
            "user": user_ans.upper() if user_ans else "",
            "correct": correct_show,
            "ok": is_c,
        })
    return details


def _can_show_details(topic: Topic) -> bool:
    """Admin ruxsat bergan yoki deadline o'tgan bo'lsa (botdagi kabi)."""
    if topic.show_detailed_results:
        return True
    return bool(topic.deadline and timezone.now() > topic.deadline)


def _topic_test_code(topic: Topic) -> str:
    """Topic.correct_answers = {"<code>": "1a2b..."} — birinchi kodni qaytaradi."""
    ca = topic.correct_answers or {}
    for k in ca.keys():
        if not str(k).startswith("/"):
            return str(k)
    return ""


def _topic_question_count(topic: Topic) -> int:
    code = _topic_test_code(topic)
    if not code:
        return 0
    answers_str = (topic.correct_answers or {}).get(code, "")
    parsed = _parse_answer_string(answers_str)
    return len(parsed)


# ────────────────── Verify endpoint ──────────────────
@method_decorator(csrf_exempt, name="dispatch")
class VerifyInitDataView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        verified, err = _verify(request)
        if err:
            return err
        u = verified.get("user") or {}
        telegram_id = verified["telegram_id"]
        student = _get_student(telegram_id)
        return Response({
            "telegram_id": telegram_id,
            "is_admin": verified["is_admin"],
            "has_profile": bool(student),
            "first_name": u.get("first_name", ""),
            "last_name": u.get("last_name", ""),
            "username": u.get("username", ""),
            "full_name": student.full_name if student else "",
        })


# ────────────────── Public topics (user) ──────────────────
@method_decorator(csrf_exempt, name="dispatch")
class PublicTopicsView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        verified, err = _verify(request)
        if err:
            return err
        student = _get_student(verified["telegram_id"])
        if not student:
            return Response({
                "results": [],
                "total": 0,
                "message": "Siz ro'yxatdan o'tmagansiz. Bot orqali avval ro'yxatdan o'ting.",
            })
        course_ids = _student_course_ids(student)
        if not course_ids:
            return Response({
                "results": [], "total": 0,
                "message": "Siz hali kurs guruhiga qo'shilmagansiz.",
            })

        qs = (
            Topic.objects.filter(course_id__in=course_ids, is_active=True, course__is_active=True)
            .select_related("course")
            .order_by("-id")
        )

        submitted_map = {}
        tasks_qs = Task.objects.filter(
            student=student, topic__in=qs, task_type="test"
        ).values("topic_id", "grade", "submitted_at")
        for t in tasks_qs:
            submitted_map[t["topic_id"]] = {
                "grade": t["grade"],
                "submitted_at": t["submitted_at"].isoformat() if t["submitted_at"] else None,
            }

        # `sinov_kodi` orqali saytdagi bir xil testga bog'langan mavzular —
        # talaba saytda allaqachon yechgan bo'lsa, bu yerda ham yashiriladi
        # (masalan ATTPRO testlar: sayt va vazifa_bot'da alohida, lekin
        # admin ikkalasiga ham bir xil sinov_kodi kiritgan bo'lsa).
        candidate_codes = {
            t.sinov_kodi for t in qs
            if t.sinov_kodi and t.id not in submitted_map
        }
        site_done_codes = set()
        if candidate_codes and student.telegram_id:
            from .site_status import check_sinov_kodi_done
            site_done_codes = check_sinov_kodi_done(student.telegram_id, candidate_codes)

        results = []
        for t in qs:
            sub = submitted_map.get(t.id)
            if sub:
                # Bajarib bo'lingan uyga vazifalar faol ro'yxatda ko'rsatilmaydi
                # (tarixi profil sahifasidagi "Uyga vazifa tarixi"da qoladi)
                continue
            if t.sinov_kodi and t.sinov_kodi in site_done_codes:
                # Saytda shu sinov_kodi bilan allaqachon yechilgan
                continue
            qcount = _topic_question_count(t)
            results.append({
                "id": t.id,
                "title": t.title,
                "course": t.course.name if t.course else "",
                "course_code": t.course.code if t.course else "",
                "savollar_soni": qcount,
                "deadline": t.deadline.isoformat() if t.deadline else None,
                "created_at": t.created_at.isoformat() if t.created_at else None,
                "already_submitted": False,
                "my_grade": None,
                "my_submitted_at": None,
            })
        return Response({"results": results, "total": len(results)})


# ────────────────── Topic info ──────────────────
@method_decorator(csrf_exempt, name="dispatch")
class TopicInfoView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, topic_id):
        verified, err = _verify(request)
        if err:
            return err
        topic = Topic.objects.filter(id=topic_id).first()
        if not topic:
            return Response({"error": "Topic topilmadi"}, status=404)
        if not topic.is_active or (topic.course_id and not topic.course.is_active):
            return Response({"error": "Topic aktiv emas"}, status=403)

        student = _get_student(verified["telegram_id"])
        if not student:
            return Response({"error": "Siz ro'yxatdan o'tmagansiz"}, status=403)
        course_ids = _student_course_ids(student)
        if topic.course_id and topic.course_id not in course_ids:
            return Response({"error": "Bu kurs sizga ochiq emas"}, status=403)

        test_code = _topic_test_code(topic)
        qcount = _topic_question_count(topic)
        prev = Task.objects.filter(
            student=student, topic=topic, task_type="test"
        ).first()

        return Response({
            "id": topic.id,
            "title": topic.title,
            "course": topic.course.name if topic.course else "",
            "test_code": test_code,
            "savollar_soni": qcount,
            "deadline": topic.deadline.isoformat() if topic.deadline else None,
            "show_detailed_results": _can_show_details(topic),
            "already_submitted": bool(prev),
            "previous": {
                "grade": prev.grade,
                "submitted_at": prev.submitted_at.isoformat() if prev.submitted_at else None,
                "test_answers": prev.test_answers if prev else None,
            } if prev else None,
        })


# ────────────────── Submit ──────────────────
@method_decorator(csrf_exempt, name="dispatch")
class SubmitAnswersView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        verified, err = _verify(request)
        if err:
            return err
        topic_id = request.data.get("topic_id")
        try:
            topic = Topic.objects.get(id=int(topic_id))
        except (Topic.DoesNotExist, TypeError, ValueError):
            return Response({"error": "Topic topilmadi"}, status=404)
        if not topic.is_active or (topic.course_id and not topic.course.is_active):
            return Response({"error": "Topic aktiv emas"}, status=403)

        student = _get_student(verified["telegram_id"])
        if not student:
            return Response({"error": "Siz ro'yxatdan o'tmagansiz"}, status=403)
        if student.is_blocked:
            return Response({"error": "Siz bloklangansiz"}, status=403)
        course_ids = _student_course_ids(student)
        if topic.course_id and topic.course_id not in course_ids:
            return Response({"error": "Bu kurs sizga ochiq emas"}, status=403)

        if Task.objects.filter(student=student, topic=topic, task_type="test").exists():
            return Response({"error": "Siz bu testni allaqachon topshirgansiz"}, status=409)

        raw_answers = request.data.get("answers") or {}
        user_answers = {}
        for k, v in raw_answers.items():
            key = str(k).strip()
            if not key.isdigit():
                continue
            s = str(v).strip().lower()
            if s in {"a", "b", "c", "d"}:
                user_answers[key] = s

        test_code = _topic_test_code(topic)
        correct_str = (topic.correct_answers or {}).get(test_code, "")
        correct_dict = _parse_answer_string(correct_str)
        score, total, fan, ped = _check_score(user_answers, correct_dict)
        jami_ball = fan + ped
        toifa = _get_toifa(jami_ball)
        percentage = round((score / total * 100), 2) if total else 0

        try:
            # Task va tanga berish bitta tranzaksiyada (views.py TaskSubmitView kabi)
            with transaction.atomic():
                Task.objects.create(
                    student=student,
                    topic=topic,
                    task_type="test",
                    test_code=test_code,
                    test_answers=_answers_to_string(user_answers),
                    grade=score,
                )
                from .coins import award_task_coins
                deadline_passed = bool(topic.deadline and timezone.now() > topic.deadline)
                award_task_coins(student, topic, score, deadline_passed, "test")
        except IntegrityError:
            return Response({"error": "Allaqachon topshirilgan"}, status=409)

        # Detailed results: admin ruxsat bergan yoki deadline o'tgan bo'lsa
        details = _build_details(correct_dict, user_answers) if _can_show_details(topic) else []

        # Markaziy reytingga qo'shiladigan ball: +5 bonus + 1 ball/to'g'ri javob
        # (matematikapro.uz ledgeri shu formula bilan yozadi — §12.2 vazifa_bot test).
        reyting_ball = REYTING_TEST_BONUS + score

        return Response({
            "topic_id": topic.id,
            "title": topic.title,
            "test_code": test_code,
            "savollar_soni": total,
            "score": score,
            "percentage": percentage,
            "fan": fan,
            "ped": ped,
            "jami_ball": jami_ball,
            "toifa": toifa,
            "reyting_ball": reyting_ball,
            "details": details,
        })


# ────────────────── Leaderboard ──────────────────
@method_decorator(csrf_exempt, name="dispatch")
class LeaderboardView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request, topic_id):
        verified, err = _verify(request)
        if err:
            return err
        topic = Topic.objects.filter(id=topic_id).first()
        if not topic:
            return Response({"error": "Topic topilmadi"}, status=404)

        qs = (
            Task.objects.filter(topic=topic, task_type="test")
            .select_related("student")
            .order_by("-grade", "submitted_at")[:100]
        )

        correct_dict = _parse_answer_string(
            (topic.correct_answers or {}).get(_topic_test_code(topic), "")
        )
        my_tg = str(verified["telegram_id"])
        results = []
        my_rank = None
        for i, t in enumerate(qs, start=1):
            user_dict = _parse_answer_string(t.test_answers or "")
            _, _, fan, ped = _check_score(user_dict, correct_dict)
            jami = fan + ped
            is_me = t.student.telegram_id == my_tg
            if is_me:
                my_rank = i
            results.append({
                "orin": i,
                "full_name": t.student.full_name,
                "grade": t.grade or 0,
                "jami_ball": jami,
                "toifa": _get_toifa(jami),
                # Markaziy reytingga qo'shilgan ball (Ballarim bilan AYNAN bir xil):
                # 5 bonus + 1 ball/to'g'ri. Ro'yxat baribir to'g'rilar soni bo'yicha
                # tartiblangan, shuning uchun o'rinlar o'zgarmaydi.
                "reyting_ball": REYTING_TEST_BONUS + (t.grade or 0),
                "is_me": is_me,
            })
        my_details = []
        details_open = _can_show_details(topic)
        if details_open:
            mine = Task.objects.filter(
                student__telegram_id=my_tg, topic=topic, task_type="test"
            ).first()
            if mine:
                my_details = _build_details(
                    correct_dict, _parse_answer_string(mine.test_answers or "")
                )
        return Response({
            "topic_id": topic.id,
            "title": topic.title,
            "savollar_soni": len(correct_dict),
            "my_details": my_details,
            "details_open": details_open,
            "my_rank": my_rank,
            "results": results,
        })


# ────────────────── Profile ──────────────────
def _achievements_for(rows, extra):
    cnt = len(rows)
    max_jami = max((r["jami_ball"] for r in rows), default=0)
    max_pct = max((r["percentage"] for r in rows), default=0)
    week_ago = timezone.now() - timezone.timedelta(days=7)
    recent = sum(1 for r in rows if r.get("_dt") and r["_dt"] >= week_ago)
    items = [
        {"id":"first","title":"Birinchi test","icon":"🎯","desc":"Birinchi test topshirildi","unlocked":cnt>=1},
        {"id":"five","title":"5 ta test","icon":"🔥","desc":"5 ta test topshirildi","unlocked":cnt>=5,"progress":min(cnt,5),"target":5},
        {"id":"ten","title":"10 ta test","icon":"💪","desc":"10 ta test topshirildi","unlocked":cnt>=10,"progress":min(cnt,10),"target":10},
        {"id":"twenty","title":"20 ta test","icon":"🏃","desc":"20 ta test topshirildi","unlocked":cnt>=20,"progress":min(cnt,20),"target":20},
        {"id":"t2","title":"2-Toifa","icon":"🥉","desc":"2-Toifa darajasi","unlocked":max_jami>=60},
        {"id":"t1","title":"1-Toifa","icon":"🥈","desc":"1-Toifa darajasi","unlocked":max_jami>=70},
        {"id":"to","title":"Oliy toifa","icon":"🥇","desc":"Oliy toifa darajasi","unlocked":max_jami>=80},
        {"id":"top","title":"Oliy +70%","icon":"💎","desc":"Eng yuqori daraja","unlocked":max_jami>=86},
        {"id":"snp","title":"Snayper","icon":"🎯","desc":"90%+ aniqlik","unlocked":max_pct>=90},
        {"id":"prf","title":"Mukammal","icon":"💯","desc":"100% to'g'ri","unlocked":max_pct>=100},
        {"id":"wk","title":"Faol hafta","icon":"📚","desc":"Haftada 3+ test","unlocked":recent>=3,"progress":min(recent,3),"target":3},
    ]
    return items


@method_decorator(csrf_exempt, name="dispatch")
class ProfileUpdateView(APIView):
    """Talaba o'z ma'lumotlarini (ism, telefon, hudud) yangilaydi."""
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        import re
        verified, err = _verify(request)
        if err:
            return err
        student = _get_student(verified["telegram_id"])
        if not student:
            return Response({"error": "Talaba topilmadi"}, status=404)

        def clean(key, maxlen):
            return str(request.data.get(key) or "").strip()[:maxlen]

        full_name = clean("full_name", 100)
        if len(full_name) < 3:
            return Response({"error": "Ism juda qisqa"}, status=400)
        phone = clean("phone", 20)
        if phone and len(re.sub(r"\D", "", phone)) < 9:
            return Response({"error": "Telefon raqam noto'g'ri"}, status=400)
        student.full_name = full_name
        student.phone = phone
        student.viloyat = clean("viloyat", 100)
        student.tuman = clean("tuman", 100)
        student.save(update_fields=["full_name", "phone", "viloyat", "tuman"])
        return Response({"ok": True, "user": {
            "telegram_id": verified["telegram_id"], "full_name": student.full_name,
            "viloyat": student.viloyat, "tuman": student.tuman, "phone": student.phone,
        }})


@method_decorator(csrf_exempt, name="dispatch")
class ProfileView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        verified, err = _verify(request)
        if err:
            return err
        student = _get_student(verified["telegram_id"])
        empty = {
            "has_profile": False,
            "overview": {"jami_testlar":0,"ortacha_ball":0,"ortacha_foiz":0,"max_ball":0,"max_jami_ball":0,"jami_togri_javob":0,"oxirgi_sana":None,"hozirgi_toifa":"—"},
            "chart": [], "fan_ped": [], "toifa_distribution": [],
            "weekly_activity": [], "achievements": [], "history": [],
            "insight": "", "trend_text": "", "trend_delta": 0,
        }
        if not student:
            return Response(empty)

        tasks = (
            Task.objects.filter(student=student, task_type="test")
            .select_related("topic", "topic__course")
            .order_by("submitted_at")
        )
        rows = []
        for t in tasks:
            if not t.topic or not t.topic.correct_answers:
                continue
            code = _topic_test_code(t.topic)
            correct_dict = _parse_answer_string(
                (t.topic.correct_answers or {}).get(code, "")
            )
            user_dict = _parse_answer_string(t.test_answers or "")
            _, total, fan, ped = _check_score(user_dict, correct_dict)
            jami_ball = fan + ped
            pct = round(((t.grade or 0) / total * 100), 2) if total else 0
            rows.append({
                "topic_id": t.topic.id,
                "title": t.topic.title,
                "course": t.topic.course.name if t.topic.course else "",
                "test_code": code,
                "savollar_soni": total,
                "score": t.grade or 0,
                "percentage": pct,
                "fan": fan,
                "ped": ped,
                "jami_ball": jami_ball,
                "toifa": _get_toifa(jami_ball),
                "created_at": t.submitted_at.isoformat() if t.submitted_at else None,
                "_dt": t.submitted_at,
            })

        total_tests = len(rows)
        if total_tests:
            avg_ball = round(sum(r["score"] for r in rows)/total_tests, 1)
            avg_pct = round(sum(r["percentage"] for r in rows)/total_tests, 1)
            max_score = max(r["score"] for r in rows)
            max_jami = max(r["jami_ball"] for r in rows)
            total_correct = sum(r["score"] for r in rows)
            last_dt = rows[-1]["created_at"]
        else:
            avg_ball = avg_pct = max_score = max_jami = total_correct = 0
            last_dt = None

        # Chart (oxirgi 20)
        chart_rows = rows[-20:]
        chart = []
        prev = None
        for r in chart_rows:
            d = None if prev is None else (r["score"] - prev)
            chart.append({
                "label": r["title"][:12] + ("…" if len(r["title"]) > 12 else ""),
                "score": r["score"],
                "percentage": r["percentage"],
                "jami_ball": r["jami_ball"],
                "delta": d,
                "created_at": r["created_at"],
            })
            prev = r["score"]

        # Fan vs Ped (oxirgi 10)
        fan_ped = [{
            "label": r["title"][:14] + ("…" if len(r["title"]) > 14 else ""),
            "fan": r["fan"],
            "ped": r["ped"],
            "jami_ball": r["jami_ball"],
        } for r in rows[-10:]]

        # Toifa distribution
        tc = {}
        for r in rows:
            tc[r["toifa"]] = tc.get(r["toifa"], 0) + 1
        order = ["Oliy +70%", "Oliy", "1-Toifa", "2-Toifa", "—"]
        toifa_distribution = [
            {"toifa": t, "count": tc.get(t, 0),
             "percent": round(tc.get(t, 0)/total_tests*100, 1) if total_tests else 0}
            for t in order if tc.get(t, 0) > 0 or not total_tests
        ]

        # Weekly activity (8 hafta)
        now = timezone.now()
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        this_week_start = today_start - timezone.timedelta(days=today_start.weekday())
        weeks = []
        for i in range(7, -1, -1):
            ws = this_week_start - timezone.timedelta(weeks=i)
            we = ws + timezone.timedelta(weeks=1)
            c = sum(1 for r in rows if r["_dt"] and ws <= r["_dt"] < we)
            weeks.append({
                "week_start": ws.date().isoformat(),
                "label": ws.strftime("%d.%m"),
                "count": c,
            })

        # Insight & trend
        total_fan = sum(r["fan"] for r in rows)
        total_ped = sum(r["ped"] for r in rows)
        if total_fan + total_ped == 0:
            insight = ""
        elif total_fan > total_ped * 1.1:
            insight = "💪 Fan blokida kuchliroqsiz. Ped blokiga e'tibor bering."
        elif total_ped > total_fan * 1.1:
            insight = "📚 Ped blokida kuchliroqsiz. Fan blokini mustahkamlang."
        else:
            insight = "⚖️ Fan va Ped balansda — ajoyib!"

        trend_text = ""
        trend_delta = 0
        if len(rows) >= 6:
            last5 = rows[-5:]
            prev5 = rows[-10:-5] if len(rows) >= 10 else rows[:-5]
            avg_last = sum(r["score"] for r in last5)/len(last5)
            avg_prev = sum(r["score"] for r in prev5)/len(prev5)
            trend_delta = round(avg_last - avg_prev, 1)
            if trend_delta > 1:
                trend_text = f"📈 Siz o'sayapsiz! Oxirgi 5 test +{trend_delta} ball"
            elif trend_delta < -1:
                trend_text = f"📉 Oxirgi 5 test {trend_delta} ball"
            else:
                trend_text = "➡️ Natijalaringiz barqaror"

        # History
        history = [{
            "topic_id": r["topic_id"],
            "title": r["title"],
            "course": r["course"],
            "test_code": r["test_code"],
            "savollar_soni": r["savollar_soni"],
            "score": r["score"],
            "percentage": r["percentage"],
            "fan": r["fan"],
            "ped": r["ped"],
            "jami_ball": r["jami_ball"],
            "toifa": r["toifa"],
            "created_at": r["created_at"],
        } for r in reversed(rows)]

        achievements = _achievements_for(rows, None)

        return Response({
            "has_profile": True,
            "user": {
                "telegram_id": verified["telegram_id"],
                "full_name": student.full_name,
                "viloyat": student.viloyat,
                "tuman": student.tuman,
                "phone": student.phone,
            },
            "overview": {
                "jami_testlar": total_tests,
                "ortacha_ball": avg_ball,
                "ortacha_foiz": avg_pct,
                "max_ball": max_score,
                "max_jami_ball": max_jami,
                "jami_togri_javob": total_correct,
                "oxirgi_sana": last_dt,
                "hozirgi_toifa": _get_toifa(max_jami),
            },
            "chart": chart,
            "fan_ped": fan_ped,
            "toifa_distribution": toifa_distribution,
            "weekly_activity": weeks,
            "achievements": achievements,
            "history": history,
            "insight": insight,
            "trend_text": trend_text,
            "trend_delta": trend_delta,
        })
