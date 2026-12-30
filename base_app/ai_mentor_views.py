"""AI matematika yordamchi Mini App: sahifa + API (initData / link-token bilan)."""
from django.shortcuts import render
from django.utils.decorators import method_decorator
from django.views.decorators.clickjacking import xframe_options_exempt
from django.views.decorators.csrf import csrf_exempt
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from . import ai_mentor
from .models import AIChatMessage, AIJob, Student
from .vazifa_webapp_views import _verify


@xframe_options_exempt
def ai_mentor_page(request):
    return render(request, "miniapp/ai_mentor.html")


class _Base(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    def _auth(self, request):
        """→ (student, unlimited, error_response)"""
        verified, err = _verify(request)
        if err:
            return None, False, err
        is_admin = verified.get("is_admin", False)
        if ai_mentor.admin_only() and not is_admin:
            return None, False, Response(
                {"error": "AI yordamchi hozircha sinov rejimida (faqat adminlar uchun)."}, status=403)
        tid = str(verified["telegram_id"])
        student = Student.objects.filter(telegram_id=tid).first()
        if not student and is_admin:
            student = Student.objects.create(telegram_id=tid, full_name=f"Admin {tid}", is_blocked=True)
        if not student:
            return None, False, Response({"error": "Talaba topilmadi"}, status=404)
        if not is_admin and not ai_mentor.is_eligible(student):
            return None, False, Response(
                {"error": "AI yordamchi faqat faol kursga to'lov qilgan talabalar uchun."}, status=403)
        return student, is_admin, None


@method_decorator(csrf_exempt, name="dispatch")
class AIStateView(_Base):
    def get(self, request):
        student, unlimited, err = self._auth(request)
        if err:
            return err
        msgs = list(AIChatMessage.objects.filter(student=student).order_by('-id')[:30])
        msgs.reverse()
        limit = ai_mentor.daily_limit()
        return Response({
            "limit": limit,
            "remaining": None if unlimited else max(0, limit - ai_mentor.used_today(student)),
            "messages": [{"role": m.role, "text": m.text, "has_image": m.has_image} for m in msgs],
        })


@method_decorator(csrf_exempt, name="dispatch")
class AIAskView(_Base):
    def post(self, request):
        student, unlimited, err = self._auth(request)
        if err:
            return err
        data = request.data
        text = str(data.get("text") or "").strip()
        image = data.get("image") or None
        media_type = str(data.get("media_type") or "image/jpeg")
        if not text and not image:
            return Response({"error": "Savol bo'sh"}, status=400)
        if len(text) > ai_mentor.MAX_TEXT_LEN:
            return Response({"error": f"Savol {ai_mentor.MAX_TEXT_LEN} belgidan oshmasin"}, status=400)
        bad = ai_mentor.validate_image(image, media_type)
        if bad:
            return Response({"error": bad}, status=400)
        status, payload = ai_mentor.submit(student, text, image, media_type, unlimited=unlimited)
        if status == 'queued':
            return Response({"status": "queued", **payload}, status=202)
        return Response({"status": status, **payload}, status=429)


@method_decorator(csrf_exempt, name="dispatch")
class AIJobView(_Base):
    def get(self, request, job_id):
        student, unlimited, err = self._auth(request)
        if err:
            return err
        job = AIJob.objects.filter(pk=job_id, student=student).first()
        if not job:
            return Response({"error": "Topilmadi"}, status=404)
        if job.status != 'done':
            ahead = AIJob.objects.filter(status__in=('pending', 'processing'), id__lt=job.id).count()
            return Response({"status": job.status, "position": ahead + 1})
        http = 502 if job.result_status == 'error' else 200
        return Response({"status": job.result_status, "text": job.result_text,
                         "remaining": ai_mentor.remaining_for(student, unlimited)}, status=http)
