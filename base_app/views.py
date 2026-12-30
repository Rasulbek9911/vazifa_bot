import logging

from reportlab.lib.pagesizes import A4, landscape
from django.db import transaction as db_transaction
from django.http import HttpResponse
from django.utils.timezone import now, timedelta
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Flowable
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Student, Task, Group, Topic, CoinWallet, CoinTransaction, AttendanceSession, Attendance, WeeklyReportSetting
from .serializers import StudentSerializer, TaskSerializer
from .coins import award_task_coins

logger = logging.getLogger(__name__)

class StudentListView(APIView):
    """
    Studentlar ro'yxati (group_id bo'yicha filter)
    GET /api/students/?group_id=1
    """
    def get(self, request):
        group_id = request.query_params.get("group_id")
        if group_id:
            students = Student.objects.filter(group_id=group_id)
        else:
            students = Student.objects.all()
        from .serializers import StudentSerializer
        serializer = StudentSerializer(students, many=True)
        return Response(serializer.data)

class StudentIsRegisteredView(APIView):
    """
    Student ro‘yxatdan o‘tgan yoki yo‘qligini tekshiradi (telegram_id)
    """

    def get(self, request, pk):
        try:
            student = Student.objects.get(telegram_id=pk)
            serializer = StudentSerializer(student)
            return Response(serializer.data)
        except Student.DoesNotExist:
            return Response({"error": "Student not found"}, status=status.HTTP_404_NOT_FOUND)


class StudentRegisterView(APIView):
    """
    Student ro'yxatdan o'tadi (telegram_id + full_name + group_id)
    Agar student mavjud bo'lsa va yangi guruh berilsa, groups ga qo'shadi
    """

    def post(self, request):
        telegram_id = request.data.get("telegram_id")
        group_id = request.data.get("group_id")
        full_name = request.data.get("full_name")
        
        # Agar student allaqachon ro'yxatdan o'tgan bo'lsa
        if telegram_id:
            try:
                student = Student.objects.get(telegram_id=telegram_id)
                
                # Agar yangi guruh berilsa, groups ga qo'shamiz
                if group_id:
                    try:
                        new_group = Group.objects.get(id=group_id)
                        
                        # Avval shu guruhda borligini tekshiramiz
                        all_groups = student.get_all_groups()
                        if new_group not in all_groups:
                            student.groups.add(new_group)
                            return Response(
                                {"message": f"{student.full_name}, siz yangi guruhga qo'shildingiz: {new_group.name}"},
                                status=status.HTTP_200_OK
                            )
                        else:
                            return Response(
                                {"error": f"Siz allaqachon {new_group.name} guruhida ro'yxatdan o'tgansiz"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                    except Group.DoesNotExist:
                        return Response(
                            {"error": "Guruh topilmadi"},
                            status=status.HTTP_404_NOT_FOUND
                        )
                
                return Response(
                    {"error": f"Siz allaqachon {student.full_name} ismi bilan ro'yxatdan o'tgansiz"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            except Student.DoesNotExist:
                pass
        
        serializer = StudentSerializer(data=request.data)
        if serializer.is_valid():
            student = serializer.save()
            return Response(StudentSerializer(student).data, status=status.HTTP_201_CREATED)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class StudentChangeGroupView(APIView):
    """
    Student guruhini almashtiradi
    """

    def patch(self, request, pk):
        try:
            student = Student.objects.get(pk=pk)
        except Student.DoesNotExist:
            return Response({"error": "Student not found"}, status=status.HTTP_404_NOT_FOUND)

        serializer = StudentSerializer(
            student, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class StudentUpdateNameView(APIView):
    """
    Student ismini o'zgartiradi (telegram_id orqali)
    PATCH /api/students/{telegram_id}/update_name/
    Body: {"full_name": "Yangi Ism"}
    """

    def patch(self, request, telegram_id):
        new_name = request.data.get("full_name", "").strip()
        
        if not new_name:
            return Response({"error": "Ism kiritilmagan"}, status=status.HTTP_400_BAD_REQUEST)
        
        if len(new_name) < 3:
            return Response({"error": "Ism juda qisqa"}, status=status.HTTP_400_BAD_REQUEST)
        
        if len(new_name) > 100:
            return Response({"error": "Ism juda uzun"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            student = Student.objects.get(telegram_id=telegram_id)
            student.full_name = new_name
            student.save()
            return Response(StudentSerializer(student).data, status=status.HTTP_200_OK)
        except Student.DoesNotExist:
            return Response({"error": "Student topilmadi"}, status=status.HTTP_404_NOT_FOUND)


class StudentResultsView(APIView):
    """
    Student natijalarini mavzular bo'yicha olish
    GET /api/students/{telegram_id}/results/
    
    Natija:
    {
        "full_name": "Student Nomi",
        "total_score": 100,
        "results": [
            {
                "topic_id": 1,
                "topic_title": "Mavzu nomi",
                "course_type": "milliy_sert",
                "tasks": [
                    {
                        "task_type": "test",
                        "grade": 45,
                        "submitted_at": "2026-01-15T10:30:00Z"
                    },
                    {
                        "task_type": "assignment",
                        "grade": 50,
                        "submitted_at": "2026-01-16T14:20:00Z"
                    }
                ],
                "average_score": 47.5
            }
        ]
    }
    """

    def get(self, request, pk):
        telegram_id = pk
        
        try:
            student = Student.objects.get(telegram_id=telegram_id)
        except Student.DoesNotExist:
            return Response({"error": "Student topilmadi"}, status=status.HTTP_404_NOT_FOUND)
        
        # Studentning barcha vazifalarini mavzular bo'yicha guruhlash
        tasks = Task.objects.filter(
            student=student
        ).select_related('topic', 'topic__course').order_by('submitted_at')
        
        # Mavzular bo'yicha guruhlash
        results_by_topic = {}
        total_score = 0
        task_count = 0
        
        for task in tasks:
            topic_id = task.topic.id
            
            if topic_id not in results_by_topic:
                results_by_topic[topic_id] = {
                    "topic_id": topic_id,
                    "topic_title": task.topic.title,
                    "course_type": task.topic.course.code if task.topic.course else None,
                    "tasks": []
                }
            
            # Vazifa ma'lumotlarini qo'shish
            task_info = {
                "task_type": task.task_type,
                "task_type_display": "📝 Test" if task.task_type == "test" else "📋 Mock test",
                "grade": task.grade if task.grade else 0,
                "submitted_at": task.submitted_at.isoformat() if task.submitted_at else None
            }
            
            results_by_topic[topic_id]["tasks"].append(task_info)
            
            if task.grade:
                total_score += task.grade
                task_count += 1
        
        # O'rtacha ballni hisoblash har bir mavzu uchun
        for topic_data in results_by_topic.values():
            if topic_data["tasks"]:
                avg_score = sum(t["grade"] for t in topic_data["tasks"]) / len(topic_data["tasks"])
                topic_data["average_score"] = round(avg_score, 2)
            else:
                topic_data["average_score"] = 0
        
        # Natijani qaytarish
        return Response({
            "full_name": student.full_name,
            "total_score": total_score,
            "total_tasks": task_count,
            "average_score": round(total_score / task_count, 2) if task_count > 0 else 0,
            "results": list(results_by_topic.values())
        }, status=status.HTTP_200_OK)


class GroupsListView(APIView):
    """
    Guruhlar ro‘yxatini qaytaradi
    """

    def get(self, request):
        from .serializers import GroupSerializer
        groups = Group.objects.filter(course__is_active=True)
        serializer = GroupSerializer(groups, many=True)
        # current_size ni ham qo'shamiz
        data = serializer.data
        for i, group in enumerate(groups):
            data[i]["current_size"] = group.enrolled_students.count()
        return Response(data)


class TopicsListView(APIView):
    """
    Mavzular ro‘yxatini qaytaradi
    """

    def get(self, request):
        from .models import Topic, Student, Group
        from .serializers import TopicSerializer
        from django.db.models import Q

        student_id = request.query_params.get('student_id')
        if student_id:
            try:
                student = Student.objects.get(telegram_id=student_id)
            except Student.DoesNotExist:
                return Response({"error": "Student topilmadi"}, status=status.HTTP_404_NOT_FOUND)
            
            # ✨ YANGI: Student barcha guruhlarini olish (group + groups)
            all_groups = student.get_all_groups()

            # Barcha course ID larni yig'ish, va har bir kurs uchun guruh(lar)ning
            # created_at cutoff'ini aniqlaymiz (yangi guruh eski mavzularni ko'rmasin)
            course_ids = set()
            course_cutoff = {}  # course_id -> datetime cutoff (None = cheklovsiz)
            for grp in all_groups:
                if grp.course:
                    course_ids.add(grp.course.id)
                    if grp.course.id not in course_cutoff:
                        course_cutoff[grp.course.id] = grp.created_at
                    elif grp.created_at is None or (
                        course_cutoff[grp.course.id] is not None
                        and grp.created_at < course_cutoff[grp.course.id]
                    ):
                        course_cutoff[grp.course.id] = grp.created_at

            # Active topiclarni filter qilish (faqat faol kurslar)
            topics_qs = Topic.objects.filter(is_active=True, course_id__in=course_ids, course__is_active=True).order_by('id')
            topics = [
                t for t in topics_qs
                if course_cutoff.get(t.course_id) is None or t.created_at >= course_cutoff[t.course_id]
            ]
        else:
            course_id = request.query_params.get('course_id')
            show_all = request.query_params.get('all')  # admin: barcha topiclar (inactive ham)
            if show_all and course_id:
                topics = Topic.objects.filter(course_id=course_id).order_by('id')
            elif course_id:
                topics = Topic.objects.filter(is_active=True, course_id=course_id).order_by('id')
            elif show_all:
                topics = Topic.objects.filter(course__isnull=False).order_by('id')
            else:
                topics = Topic.objects.filter(is_active=True, course__isnull=False).order_by('id')
        serializer = TopicSerializer(topics, many=True)
        return Response(serializer.data)

class TopicDetailView(APIView):
    """
    Bitta mavzu detail (GET)
    """
    def get(self, request, pk):
        try:
            topic = Topic.objects.get(pk=pk)
        except Topic.DoesNotExist:
            return Response({"error": "Mavzu topilmadi"}, status=status.HTTP_404_NOT_FOUND)
        from .serializers import TopicSerializer
        serializer = TopicSerializer(topic)
        return Response(serializer.data)

    def patch(self, request, pk):
        try:
            topic = Topic.objects.get(pk=pk)
        except Topic.DoesNotExist:
            return Response({"error": "Mavzu topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        correct_answers = request.data.get("correct_answers")
        if correct_answers is not None:
            topic.correct_answers = correct_answers
            topic.save()
            from .serializers import TopicSerializer
            serializer = TopicSerializer(topic)
            return Response(serializer.data, status=status.HTTP_200_OK)
        return Response({"error": "correct_answers kerak"}, status=status.HTTP_400_BAD_REQUEST)


class TaskSubmitView(APIView):
    """
    Student vazifa yuboradi (telegram_id, topic_id, task_type, file_link/test_code/test_answers, grade)
    course_type avtomatik topic.course dan olinadi
    """

    def post(self, request):
        telegram_id = request.data.get("student_id")   # bu aslida telegram_id
        topic_id = request.data.get("topic_id")
        task_type = request.data.get("task_type", "test")
        file_link = request.data.get("file_link")
        files = request.data.get("files")
        test_code = request.data.get("test_code")
        test_answers = request.data.get("test_answers")
        grade = request.data.get("grade")

        # Studentni telegram_id orqali topamiz
        try:
            student = Student.objects.get(telegram_id=telegram_id)
        except Student.DoesNotExist:
            logger.error(f"Student topilmadi: telegram_id={telegram_id}")
            return Response({"error": "Student topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        # Topic'ni topib, course_type ni aniqlaymiz
        try:
            topic = Topic.objects.get(id=topic_id)
        except Topic.DoesNotExist:
            logger.error(f"Topic topilmadi: topic_id={topic_id}")
            return Response({"error": "Topic topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        # Serializerga model PKlarini beramiz
        data = {
            "student_id": student.id,   # PK kerak
            "topic_id": topic_id,
            "task_type": task_type,
            # course_type yubormaslik - u deprecated va validatsiya muammosi keltirib chiqaradi
            # Backend topicdan kerak bo'lsa oladi
        }
        
        # Optional fields
        if files:
            data["files"] = files
            data["file_link"] = files[0].get("file_id")  # backward compat
        elif file_link:
            data["file_link"] = file_link
        if test_code:
            data["test_code"] = test_code
        if test_answers:
            data["test_answers"] = test_answers
        if grade is not None:
            data["grade"] = grade
        
        logger.info(f"TaskSubmitView payload: {data}")
        
        serializer = TaskSerializer(data=data)

        if serializer.is_valid():
            coin_info = None
            try:
                with db_transaction.atomic():
                    task = serializer.save()
                    logger.info(f"Task saqlandi: task_id={task.id}, student={student.full_name}, topic={topic.title}")

                    # Test uchun tanga berish (grade set bo'lsa) — Task saqlash bilan
                    # bitta tranzaksiyada, aks holda Task yozilib, tanga berish
                    # muvaffaqiyatsiz bo'lganda "Task bor-u, tanga yo'q" holati paydo bo'ladi.
                    if task.task_type == 'test' and task.grade is not None:
                        from django.utils import timezone as tz
                        deadline_passed = bool(topic.deadline and tz.now() > topic.deadline)
                        coin_info = award_task_coins(student, topic, task.grade, deadline_passed, 'test')
            except Exception as e:
                logger.error(f"Task saqlash/tanga berish xatoligi: {e}")
                return Response(
                    {"error": "Ichki xatolik, qayta urinib ko'ring"},
                    status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                )

            resp_data = TaskSerializer(task).data
            if coin_info:
                resp_data['coin_info'] = coin_info
            return Response(resp_data, status=status.HTTP_201_CREATED)

        logger.error(f"Serializer validation xatolari: {serializer.errors}, telegram_id={telegram_id}, topic_id={topic_id}")
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


class TaskListView(APIView):
    """
    Student vazifalari ro'yxati (hamma yoki faqat student_id bo'yicha)
    GET /api/tasks/
    GET /api/tasks/?student_id=123456
    """

    def get(self, request):
        student_id = request.query_params.get("student_id")

        if student_id:
            try:
                student = Student.objects.get(telegram_id=student_id)
            except Student.DoesNotExist:
                return Response(
                    {"error": "Student topilmadi"},
                    status=status.HTTP_404_NOT_FOUND
                )
            tasks = Task.objects.filter(student=student)
        else:
            tasks = Task.objects.all()

        serializer = TaskSerializer(tasks, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)


class TaskUpdateView(APIView):
    """
    Taskni yangilash (asosan grade qo‘yish)
    PATCH /api/tasks/<id>/
    """

    def patch(self, request, pk):
        try:
            task = Task.objects.get(pk=pk)
        except Task.DoesNotExist:
            return Response({"error": "Task topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        grade = request.data.get("grade")
        if grade not in [3, 4, 5]:
            return Response({"error": "Noto‘g‘ri baho"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            with db_transaction.atomic():
                task.grade = grade
                task.save()
                # Assignment uchun tanga berish (bir marta) — grade saqlash bilan
                # bitta tranzaksiyada, aks holda "grade bor-u, tanga yo'q" holati paydo bo'ladi.
                award_task_coins(task.student, task.topic, task.grade, False, 'assignment')
        except Exception as e:
            logger.error(f"Assignment saqlash/tanga berish xatoligi: {e}")
            return Response(
                {"error": "Ichki xatolik, qayta urinib ko'ring"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(TaskSerializer(task).data, status=status.HTTP_200_OK)


class RotatedText(Flowable):
    """Matnni 90 daraja aylantiradi (pastdan tepaga)"""
    def __init__(self, text, font_name='Helvetica', font_size=6):
        Flowable.__init__(self)
        self.text = text
        self.font_name = font_name
        self.font_size = font_size

    def draw(self):
        canvas = self.canv
        canvas.saveState()
        canvas.rotate(90)
        canvas.setFont(self.font_name, self.font_size)
        canvas.drawString(3, -self.font_size * 0.8, self.text)
        canvas.restoreState()

    def wrap(self, availWidth, availHeight):
        text_width = stringWidth(self.text, self.font_name, self.font_size)
        self.width = availWidth
        self.height = text_width + 6
        return self.width, self.height


class WeeklyReportPDFView(APIView):
    def get(self, request, group_id):
        try:
            group = Group.objects.get(id=group_id)
        except Group.DoesNotExist:
            return HttpResponse("Group not found", status=404)

        students = group.enrolled_students.all()

        # Haftalik report qaysi mavzularni ko'rsatishi (standart: oxirgi 10 ta, yoki admin belgilagan aniq/avtomatik oy)
        weekly_setting = WeeklyReportSetting.objects.first()
        report_year, report_month = None, None
        if weekly_setting and weekly_setting.mode == 'auto':
            from django.utils import timezone as tz_now
            today_local = tz_now.localtime(tz_now.now())
            report_year, report_month = today_local.year, today_local.month
        elif weekly_setting and weekly_setting.mode == 'month' and weekly_setting.year and weekly_setting.month:
            report_year, report_month = weekly_setting.year, weekly_setting.month
        month_mode = bool(report_year and report_month)

        # Guruhning course yoki course_type'iga mos mavzularni olamiz
        group_course = getattr(group, "course", None)
        if group_course:
            # Guruh yaratilishidan OLDINGI mavzular bu guruh uchun hisobga olinmaydi
            # (yangi qo'shilgan guruh eski mavzular bo'yicha 0 ball bilan ko'rinmasin)
            topic_filter = dict(is_active=True, course=group.course, course__is_active=True)
            if group.created_at:
                topic_filter['created_at__gte'] = group.created_at

            if month_mode:
                # Faqat shu oyda faollashtirilgan (activated_at) mavzular
                all_topics = Topic.objects.filter(
                    activated_at__year=report_year, activated_at__month=report_month,
                    **topic_filter,
                ).order_by('id')
                topics = list(all_topics)
            else:
                # Barcha active topiclarni olamiz (id bo'yicha tartibda), oxirgi 10 tasi ko'rsatiladi
                all_topics = Topic.objects.filter(**topic_filter).order_by('id')
                topics_list = list(all_topics)
                topics = topics_list[-10:] if len(topics_list) >= 10 else topics_list
        else:
            topics = []
            all_topics = Topic.objects.none()

        # Agar active mavzu yo'q bo'lsa, PDF yaratmaymiz
        if not topics:
            return HttpResponse("No active topics", status=404)

        # Font
        try:
            pdfmetrics.registerFont(TTFont('DejaVuSans', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'))
            pdfmetrics.registerFont(TTFont('DejaVuSans-Bold', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'))
            font_name = 'DejaVuSans'
            font_name_bold = 'DejaVuSans-Bold'
        except:
            font_name = 'Helvetica'
            font_name_bold = 'Helvetica-Bold'

        from reportlab.lib.styles import ParagraphStyle
        from reportlab.lib.enums import TA_LEFT, TA_CENTER
        from django.utils import timezone as tz

        # Sarlavha stillari
        title_style = ParagraphStyle(
            'WeeklyTitle',
            fontName=font_name_bold,
            fontSize=14,
            leading=18,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#1A3A6E"),
            spaceAfter=4,
        )
        subtitle_style = ParagraphStyle(
            'WeeklySubtitle',
            fontName=font_name,
            fontSize=10,
            leading=13,
            alignment=TA_CENTER,
            textColor=colors.HexColor("#444444"),
            spaceAfter=8,
        )

        course_name = group.course.name if group.course else "—"
        today = tz.localtime(tz.now()).strftime("%d.%m.%Y")
        title_para = Paragraph("HAFTALIK HISOBOT", title_style)
        oy_nomlari = ["", "Yanvar", "Fevral", "Mart", "Aprel", "May", "Iyun",
                      "Iyul", "Avgust", "Sentabr", "Oktabr", "Noyabr", "Dekabr"]
        if month_mode:
            davr_str = f"{oy_nomlari[report_month]} {report_year}"
            subtitle_para = Paragraph(
                f"Guruh: <b>{group.name}</b>  |  Kurs: <b>{course_name}</b>  |  Davr: <b>{davr_str}</b>  |  Sana: <b>{today}</b>",
                subtitle_style,
            )
        else:
            subtitle_para = Paragraph(
                f"Guruh: <b>{group.name}</b>  |  Kurs: <b>{course_name}</b>  |  Sana: <b>{today}</b>",
                subtitle_style,
            )

        # Ism ustuni stili
        name_style = ParagraphStyle(
            'NameStyle',
            fontName=font_name,
            fontSize=7,
            leading=9,
            alignment=TA_LEFT,
            wordWrap='LTR',
        )

        # Header qatori
        talaba_style = ParagraphStyle(
            'TalabaHdr',
            fontName=font_name_bold,
            fontSize=8,
            alignment=TA_CENTER,
            textColor=colors.white,
        )
        header = [Paragraph("Talaba", talaba_style)]
        for t in topics:
            header.append(RotatedText(t.title, font_name, 6))
        header.append(RotatedText("Umumiy o'rtacha", font_name_bold, 6))
        data = [header]

        # Studentlar uchun qatordan-qatordan to'ldirish
        student_rows = []
        for student in students:
            # Ismni Paragraph sifatida qo'shamiz - avtomatik word wrap
            row = [Paragraph(student.full_name, name_style)]
            grades_10 = []  # Oxirgi 10 ta topic uchun
            
            for topic in topics:
                task_type = 'test' if topic.correct_answers else 'assignment'

                # Faqat shu kurs uchun taskni olamiz
                task = Task.objects.filter(
                    student=student,
                    topic=topic,
                    task_type=task_type,
                    topic__course=group.course
                ).first()

                if task and task.grade is not None:
                    grade = task.grade
                else:
                    grade = 0

                row.append(str(grade) if grade > 0 else "—")
                grades_10.append(grade)
            
            # Umumiy o'rtacha bahoni hisoblash (barcha active topiclar bo'yicha)
            # Bajarmagan mavzular ham 0 ball sifatida hisobga olinadi
            total_topics_count = all_topics.count()
            all_grades_sum = 0
            for topic in all_topics:
                task_type = 'test' if topic.correct_answers else 'assignment'
                task = Task.objects.filter(
                    student=student,
                    topic=topic,
                    task_type=task_type,
                    topic__course=group.course
                ).first()
                
                if task and task.grade is not None:
                    all_grades_sum += task.grade
            
            # Umumiy o'rtacha (barcha active topiclar soniga bo'linadi, bajarmagan = 0)
            if total_topics_count > 0:
                overall_avg = all_grades_sum / total_topics_count
                row.append(f"{overall_avg:.1f}")
                student_rows.append((row, overall_avg))
            else:
                row.append("—")
                student_rows.append((row, 0))
        
        # Umumiy o'rtacha bo'yicha kamayish tartibida sort
        student_rows.sort(key=lambda x: x[1], reverse=True)
        
        # Qatorlarni qo'shamiz
        for row, _ in student_rows:
            data.append(row)

        # PDF response
        response = HttpResponse(content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="weekly_report_{group.name}.pdf"'

        from reportlab.lib.pagesizes import A3
        
        doc = SimpleDocTemplate(response, pagesize=landscape(A3), 
                                leftMargin=15, rightMargin=15, 
                                topMargin=15, bottomMargin=15)
        
        # Sahifa o'lchamlari
        page_width = landscape(A3)[0] - 30  # minus margins
        
        # Ustun kengliklarini hisoblash
        num_topics = len(topics)

        # Ism ustuni uchun 200 point (uzun ismlar wrap bo'lib to'liq ko'rinadi)
        name_col_width = 200

        # Qolgan joy mavzular va umumiy o'rtacha uchun
        # avg ustun topic_col_width * 1.2 bo'lgani uchun (num_topics + 1.2) ga bo'lamiz
        topic_col_width = (page_width - name_col_width) / (num_topics + 1.2)

        # Har bir mavzu uchun minimal 22 point
        topic_col_width = max(topic_col_width, 22)

        col_widths = [name_col_width]  # Ism
        col_widths.extend([topic_col_width] * num_topics)  # Mavzular
        col_widths.append(topic_col_width * 1.2)  # Umumiy o'rtacha biroz kengroq
        
        table = Table(data, colWidths=col_widths, repeatRows=1)

        # Header ranglari: "Talaba" — to'q ko'k, mavzular — navbatma-navbat 2 ko'k,
        # "Umumiy o'rtacha" — yashil
        COLOR_DARK   = colors.HexColor("#1A3A6E")
        COLOR_ODD    = colors.HexColor("#2E5596")
        COLOR_EVEN   = colors.HexColor("#3A6BC4")
        COLOR_GREEN  = colors.HexColor("#1B6B3A")
        COLOR_ROW_ALT = colors.HexColor("#EEF2FA")

        hdr_cmds = [
            ("BACKGROUND", (0, 0), (0, 0), COLOR_DARK),   # Talaba ustuni
        ]
        for i in range(num_topics):
            col = i + 1
            bg = COLOR_ODD if i % 2 == 0 else COLOR_EVEN
            hdr_cmds.append(("BACKGROUND", (col, 0), (col, 0), bg))
        last_col = num_topics + 1
        hdr_cmds.append(("BACKGROUND", (last_col, 0), (last_col, 0), COLOR_GREEN))

        style = TableStyle([
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("ALIGN", (0, 1), (0, -1), "LEFT"),
            ("ALIGN", (1, 0), (-1, -1), "CENTER"),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("FONTNAME", (0, 0), (-1, 0), font_name_bold),
            ("FONTNAME", (0, 1), (-1, -1), font_name),
            ("FONTSIZE", (0, 0), (-1, -1), 7),
            ("TOPPADDING", (0, 0), (-1, -1), 3),
            ("BOTTOMPADDING", (0, 0), (-1, 0), 6),
            ("BOTTOMPADDING", (0, 1), (-1, -1), 3),
            ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#AAAAAA")),
            ("LINEBELOW", (0, 0), (-1, 0), 1.5, colors.HexColor("#0D2347")),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, COLOR_ROW_ALT]),
        ] + hdr_cmds)
        table.setStyle(style)

        doc.build([title_para, subtitle_para, table])
        return response

# vazifalar topshirmagan studentlarni tekshiradi
class UnsubmittedTasksCheckView(APIView):
    def get(self, request):
        # faqat faol kurslarning o’tilgan mavzulari
        active_topics = Topic.objects.filter(is_active=True, course__is_active=True)

        data = []
        for student in Student.objects.all():
            # studentning bajarganlari
            submitted_tasks = Task.objects.filter(student=student, topic__in=active_topics)

            # qaysi mavzularni bajarmagan
            unsubmitted = active_topics.exclude(id__in=submitted_tasks.values_list("topic_id", flat=True))

            # agar bajarilmagan bo‘lsa – ro‘yxatga qo‘shamiz
            if unsubmitted.exists():
                data.append({
                    "student": student.full_name,
                    "telegram_id": student.telegram_id,
                    "unsubmitted_count": unsubmitted.count(),
                    "unsubmitted_topics": [t.title for t in unsubmitted]
                })

                # 🔔 ogohlantirish (student)
                # Bot orqali yuboriladigan joyda ishlatiladi
                if unsubmitted.count() >= 3:
                    # 🔔 Adminni ham ogohlantirish kerak bo'ladi
                    pass

        return Response(data, status=status.HTTP_200_OK)


# Invite Code views
class CreateInviteCodeView(APIView):
    """
    Admin invite code yaratadi
    POST /api/invites/create/
    """
    def post(self, request):
        from .models import InviteCode
        from .serializers import InviteCodeSerializer
        import uuid
        
        admin_id = request.data.get("admin_id")
        if not admin_id:
            return Response({"error": "admin_id kerak"}, status=status.HTTP_400_BAD_REQUEST)
        
        # Yangi invite code yaratish
        invite = InviteCode.objects.create(
            code=str(uuid.uuid4())[:8],  # 8 belgili kod
            created_by=admin_id
        )
        
        serializer = InviteCodeSerializer(invite)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class ValidateInviteCodeView(APIView):
    """
    Invite code ni tekshirish va ishlatish
    POST /api/invites/validate/
    """
    def post(self, request):
        from .models import InviteCode
        from django.utils import timezone
        
        code = request.data.get("code")
        user_id = request.data.get("user_id")
        
        if not code or not user_id:
            return Response({"error": "code va user_id kerak"}, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            invite = InviteCode.objects.get(code=code)
        except InviteCode.DoesNotExist:
            return Response({"error": "Invite code topilmadi"}, status=status.HTTP_404_NOT_FOUND)
        
        if invite.is_used:
            return Response({"error": "Bu invite code allaqachon ishlatilgan"}, status=status.HTTP_400_BAD_REQUEST)
        
        # Invite code ni ishlatilgan deb belgilash
        invite.is_used = True
        invite.used_by = user_id
        invite.used_at = timezone.now()
        invite.save()
        
        return Response({"success": True, "message": "Invite code qabul qilindi"}, status=status.HTTP_200_OK)


class TopicCreateView(APIView):
    """
    Yangi Topic yaratish (Admin uchun)
    POST /api/topics/create/
    Body: {
        "course_id": 1,
        "title": "Mavzu nomi",
        "deadline": "2026-02-15T23:59:59Z",  # optional
        "is_active": false  # default: false
    }
    """
    def post(self, request):
        from .models import Topic, Course
        from .serializers import TopicSerializer
        from django.utils.dateparse import parse_datetime
        
        course_id = request.data.get("course_id")
        title = request.data.get("title")
        deadline_str = request.data.get("deadline")
        is_active = request.data.get("is_active", False)
        show_detailed_results = request.data.get("show_detailed_results", False)
        
        # Validatsiya
        if not course_id or not title:
            return Response(
                {"error": "course_id va title majburiy"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Course mavjudligini tekshirish
        try:
            course = Course.objects.get(id=course_id)
        except Course.DoesNotExist:
            return Response(
                {"error": "Course topilmadi"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Deadline ni parse qilish
        deadline = None
        if deadline_str:
            deadline = parse_datetime(deadline_str)
            if not deadline:
                return Response(
                    {"error": "Deadline formati noto'g'ri. ISO 8601 format: 2026-02-15T23:59:59Z"},
                    status=status.HTTP_400_BAD_REQUEST
                )
        
        # Topic yaratish
        topic = Topic.objects.create(
            course=course,
            title=title,
            deadline=deadline,
            is_active=is_active,
            show_detailed_results=show_detailed_results
        )
        
        serializer = TopicSerializer(topic)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class StudentResultsView(APIView):
    """
    Studentning barcha mavzulardagi natijalarini qaytaradi
    GET /api/student/<telegram_id>/results/
    
    Javob formati:
    {
        "telegram_id": "123456",
        "full_name": "Ali Valiyev",
        "results": [
            {
                "topic_id": 1,
                "topic_title": "1-mavzu",
                "grade": 35
            },
            {
                "topic_id": 2,
                "topic_title": "2-mavzu", 
                "grade": 34
            },
            {
                "topic_id": 5,
                "topic_title": "5-mavzu",
                "grade": 0
            }
        ]
    }
    """
    
    def get(self, request, telegram_id):
        try:
            student = Student.objects.get(telegram_id=telegram_id)
        except Student.DoesNotExist:
            return Response(
                {"error": "Student not found"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Studentning guruhlarini olish
        student_groups = student.groups.all()
        if not student_groups.exists():
            return Response(
                {"error": "Student has no groups"},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # Studentning faqat faol kurslarini olish
        student_courses = []
        for group in student_groups:
            if group.course and group.course.is_active:
                student_courses.append(group.course)

        # Agar faol kurs bo'lmasa, bo'sh javob qaytaramiz
        if not student_courses:
            response_data = {
                "telegram_id": student.telegram_id,
                "full_name": student.full_name,
                "results": []
            }
            return Response(response_data, status=status.HTTP_200_OK)

        # Faqat student tegishli faol kurslar bo'yicha mavzularni olish
        all_topics = Topic.objects.filter(
            is_active=True,
            course__in=student_courses
        ).order_by('id')
        
        results = []
        for topic in all_topics:
            # Ushbu mavzudan studentning vazifasini qidirish
            # (bir mavzuga ham test, ham mock test yuborilgan bo'lishi mumkin —
            # shu holatda eng yuqori bahoni ko'rsatamiz)
            task = Task.objects.filter(student=student, topic=topic).order_by('-grade').first()
            grade = task.grade if task and task.grade is not None else 0
            
            results.append({
                "topic_id": topic.id,
                "topic_title": topic.title,
                "grade": grade
            })
        
        response_data = {
            "telegram_id": student.telegram_id,
            "full_name": student.full_name,
            "results": results
        }
        
        return Response(response_data, status=status.HTTP_200_OK)


class CoursesListView(APIView):
    """Barcha kurslar ro'yxati. ?all=1 — nofaol kurslar ham (admin uchun)"""
    def get(self, request):
        from .models import Course
        show_all = request.query_params.get('all')
        if show_all:
            courses = Course.objects.all().order_by('id')
        else:
            courses = Course.objects.filter(is_active=True).order_by('id')
        data = [{"id": c.id, "name": c.name, "code": c.code} for c in courses]
        return Response(data)


class StudentCourseMembershipView(APIView):
    """
    Tashqi (pullik test) bot uchun: berilgan telegram_id shu kursning Telegram
    guruhi/kanalida hozir a'zomi — shunga qarab tashqi bot testni tekin qiladi.

    Student.groups (M2M) ro'yxatdan o'tishda to'ldiriladi va foydalanuvchi
    guruhdan chiqib ketgandan keyin ham saqlanib qoladi (hech qayerda
    olib tashlanmaydi) — shu sabab u yolg'iz ishonchli manba bo'la olmaydi.
    getChatMember orqali Telegramdan jonli tekshirish kerak, lekin bu tashqi
    HTTP chaqiruv ba'zan sekinlashib, tashqi serverni timeout'ga (499)
    uchratgan (talaba haqiqatda a'zo bo'lsa ham "topilmadi" deb qaytgan).

    Shu sabab javob DOIM DB'dan (tez, millisekundlarda) qaytariladi; jonli
    tekshiruv esa fon oqimida (background thread, javobni kutmasdan) ishlaydi
    va agar talaba guruhdan/kanaldan chiqib ketgan bo'lsa, natija
    ExternalCourseMembershipCache'ga yozib qo'yiladi — shundan keyingi
    so'rovlar to'g'ri "a'zo emas" javobini oladi (bir necha soniya/daqiqa
    kechikish bilan, lekin hech qachon timeout bo'lmaydi).

    GET /api/students/<telegram_id>/course-membership/<course_id>/
    Response: {"is_member": true/false}
    """
    permission_classes = [AllowAny]

    LIVE_MEMBER_STATUSES = {'member', 'administrator', 'creator', 'restricted'}

    def get(self, request, telegram_id, course_id):
        """Event-sourced: CourseMembership real-time yozadi (chat_member handler).

        Hot path'da Telegram getChatMember chaqirilmaydi — DB'dan 1ms javob.
        Fallback: agar CourseMembership yo'q bo'lsa (bootstrap qilinmagan
        user), Student.groups + ExternalCourseMembershipCache'ga tayanamiz.

        Oxirgi fallback: DB umuman "a'zo emas" desa (yoki Student yozuvi yo'q),
        kurs guruhlariga jonli getChatMember bilan tekshiramiz — user bot'ga
        ro'yxatdan o'tmagan bo'lsa ham guruhda a'zo bo'lsa aniqlanadi.
        Natija Django cache'da 30 daq saqlanadi (spam so'rovlar uchun)."""
        import threading
        from django.db.models import Q
        from .models import Student, CourseMembership, ExternalCourseMembershipCache

        telegram_id = str(telegram_id)
        student = Student.objects.filter(telegram_id=telegram_id).only('id').first()
        if not student:
            # Student yozuvi umuman yo'q → jonli Telegram tekshiruvi
            return Response({"is_member": self._live_telegram_check(telegram_id, course_id)})

        # Asosiy: event-sourced tekshiruv (chat_member update natijasi)
        cm_exists = CourseMembership.objects.filter(
            student=student, course_id=course_id
        ).exists()
        if cm_exists:
            is_member = CourseMembership.objects.filter(
                student=student,
                course_id=course_id,
                status='active',
            ).filter(
                Q(group_joined_at__isnull=False, group_left_at__isnull=True) |
                Q(channel_joined_at__isnull=False, channel_left_at__isnull=True)
            ).exists()
            if is_member:
                return Response({"is_member": True})
            # DB "a'zo emas" desa, jonli tekshiruv — user CM'siz guruhga qo'shilgan bo'lishi mumkin
            return Response({"is_member": self._live_telegram_check(telegram_id, course_id)})

        # Fallback (bootstrap qilinmagan eski userlar uchun): eski logika
        db_member = student.groups.filter(course_id=course_id).exists()
        is_member = db_member
        if db_member:
            cached = ExternalCourseMembershipCache.objects.filter(
                student=student, course_id=course_id
            ).first()
            if cached and not cached.is_live_member:
                is_member = False
            threading.Thread(
                target=self._live_verify,
                args=(student.id, course_id),
                daemon=True,
            ).start()
            if is_member:
                return Response({"is_member": True})

        # DB'da yo'q → jonli Telegram tekshiruvi
        return Response({"is_member": self._live_telegram_check(telegram_id, course_id)})

    @classmethod
    def _live_telegram_check(cls, telegram_id: str, course_id) -> bool:
        """Kurs guruhlari va kanaliga getChatMember chaqirib, user a'zomi aniqlaydi.

        Natija Django cache'da 30 daq saqlanadi. Har chaqiruv Telegram'ga bir necha
        so'rov jo'natishi mumkin — hech qaysi guruhda a'zo bo'lmasa 16 guruh × ~200ms
        = 3-4 sekund. Birinchi 'member/administrator/creator' topilganda darhol True
        qaytadi. Cache negative javobni ham saqlaydi (5 daq) — DDoS'dan himoya.
        """
        from django.core.cache import cache
        from .models import Course, Group
        from .bot_utils import get_chat_member_status

        cache_key = f"tg_live_member:{course_id}:{telegram_id}"
        cached = cache.get(cache_key)
        if cached is not None:
            return cached == '1'

        chat_ids = list(
            Group.objects.filter(course_id=course_id, telegram_group_id__isnull=False)
            .exclude(telegram_group_id='')
            .values_list('telegram_group_id', flat=True)
        )
        course = Course.objects.filter(id=course_id).only('channel_telegram_id').first()
        if course and course.channel_telegram_id:
            chat_ids.append(course.channel_telegram_id)

        if not chat_ids:
            cache.set(cache_key, '0', 300)
            return False

        # Guruhlarni PARALLEL tekshiramiz (ketma-ket 16 × ~200ms o'rniga ~1 so'rov vaqti),
        # qisqa timeout bilan — worker uzoq band bo'lib qolmasin.
        from concurrent.futures import ThreadPoolExecutor, as_completed
        chat_ids = chat_ids[:20]
        pool = ThreadPoolExecutor(max_workers=min(8, len(chat_ids)))
        try:
            futures = [pool.submit(get_chat_member_status, c, telegram_id, 3) for c in chat_ids]
            try:
                for fut in as_completed(futures, timeout=6):
                    try:
                        tg_status = fut.result()
                    except Exception:
                        continue
                    if tg_status in cls.LIVE_MEMBER_STATUSES:
                        cache.set(cache_key, '1', 30 * 60)  # 30 daq
                        return True
            except Exception:
                # umumiy 6 s tugadi — natijani keshlamaymiz (qayta urinish mumkin)
                return False
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

        cache.set(cache_key, '0', 5 * 60)  # 5 daq (kelajakda a'zo bo'lishi mumkin)
        return False

    @classmethod
    def _live_verify(cls, student_id, course_id):
        """Fon oqimida ishlaydi — so'rov javobini bloklamaydi. Telegramdan jonli
        holatni tekshirib, ExternalCourseMembershipCache'ni yangilaydi."""
        from .models import Student, Course, ExternalCourseMembershipCache
        from .bot_utils import get_chat_member_status

        try:
            student = Student.objects.get(id=student_id)
        except Student.DoesNotExist:
            return

        chat_ids = list(
            student.groups.filter(course_id=course_id, telegram_group_id__isnull=False)
            .exclude(telegram_group_id='')
            .values_list('telegram_group_id', flat=True)
        )
        course = Course.objects.filter(id=course_id).first()
        if course and course.channel_telegram_id:
            chat_ids.append(course.channel_telegram_id)

        if not chat_ids:
            return

        reachable = False
        is_live_member = False
        for chat_id in chat_ids:
            tg_status = get_chat_member_status(chat_id, student.telegram_id)
            if tg_status is None:
                continue
            reachable = True
            if tg_status in cls.LIVE_MEMBER_STATUSES:
                is_live_member = True
                break

        if not reachable:
            return

        ExternalCourseMembershipCache.objects.update_or_create(
            student=student, course_id=course_id,
            defaults={'is_live_member': is_live_member},
        )


class StudentActiveCoursesView(APIView):
    """
    matematikapro.uz sayti uchun: telegram_id bo'yicha foydalanuvchi qaysi faol
    kurslarga a'zo — birgina so'rov bilan qaytariladi.

    GET /api/students/<telegram_id>/active-courses/
    Response: {
        "has_access": true,
        "telegram_id": "123",
        "courses": [{"id": 1, "code": "attestatsiya", "name": "Attestatsiya"}]
    }

    Xavfsizlik: X-API-Key header tekshiruvi (VAZIFA_BOT_API_KEY env orqali).
    A'zolik tekshiruvi StudentCourseMembershipView bilan bir xil mantiqda:
    DB dan tez javob + fon oqimida jonli Telegram tekshiruvi (kesh yangilanadi).
    """
    permission_classes = [AllowAny]

    def get(self, request, telegram_id):
        """Event-sourced: CourseMembership orqali faol a'zoliklar.

        Hot path'da Telegram API chaqirilmaydi. Bootstrap qilinmagan
        userlar uchun Student.groups + ExternalCourseMembershipCache
        fallback ishlatiladi."""
        import os
        import threading
        from django.db.models import Q
        from .models import Student, Course, CourseMembership, ExternalCourseMembershipCache

        expected_key = os.environ.get('VAZIFA_BOT_API_KEY', '').strip()
        if expected_key:
            provided = request.headers.get('X-Api-Key', '').strip()
            if provided != expected_key:
                return Response({"detail": "Unauthorized"}, status=status.HTTP_401_UNAUTHORIZED)

        telegram_id = str(telegram_id)
        student = Student.objects.filter(telegram_id=telegram_id).only('id').first()
        if not student:
            return Response({"has_access": False, "telegram_id": telegram_id, "courses": []})

        # 1) Event-sourced: faol CourseMembership'lar
        cm_course_ids = list(
            CourseMembership.objects.filter(
                student=student, status='active', course__is_active=True,
            ).filter(
                Q(group_joined_at__isnull=False, group_left_at__isnull=True) |
                Q(channel_joined_at__isnull=False, channel_left_at__isnull=True)
            ).values_list('course_id', flat=True)
        )

        # 2) Bootstrap qilinmagan userlar uchun eski logika (fallback)
        cm_all_course_ids = set(
            CourseMembership.objects.filter(student=student)
            .values_list('course_id', flat=True)
        )
        legacy_courses = list(
            Course.objects.filter(
                is_active=True,
                groups__enrolled_students=student,
            ).exclude(id__in=cm_all_course_ids).distinct()
            .values('id', 'code', 'name')
        )
        if legacy_courses:
            legacy_ids = [c['id'] for c in legacy_courses]
            stale_ids = set(
                ExternalCourseMembershipCache.objects.filter(
                    student=student, course_id__in=legacy_ids, is_live_member=False,
                ).values_list('course_id', flat=True)
            )
            for c in legacy_courses:
                if c['id'] not in stale_ids:
                    cm_course_ids.append(c['id'])
                threading.Thread(
                    target=StudentCourseMembershipView._live_verify,
                    args=(student.id, c['id']),
                    daemon=True,
                ).start()

        if not cm_course_ids:
            return Response({"has_access": False, "telegram_id": telegram_id, "courses": []})

        courses = list(
            Course.objects.filter(id__in=cm_course_ids, is_active=True)
            .values('id', 'code', 'name')
        )
        return Response({
            "has_access": bool(courses),
            "telegram_id": telegram_id,
            "courses": courses,
        })


class CourseTopicsView(APIView):
    """
    Kurs bo'yicha topiclar va har biridagi unique qatnashuvchilar soni
    GET /api/kurslar/<id>/topiclar/
    Response: [{code, name, count}]
    """
    permission_classes = [AllowAny]

    def get(self, request, pk):
        from django.db.models import Count
        from .models import Course, Topic

        if not Course.objects.filter(pk=pk).exists():
            return Response({"error": "Kurs topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        topics = Topic.objects.filter(course_id=pk).order_by('-id')

        results = []
        for topic in topics:
            if not topic.correct_answers:
                continue
            for code in topic.correct_answers:
                count = (
                    Task.objects
                    .filter(task_type='test', test_code=code)
                    .values('student')
                    .distinct()
                    .count()
                )
                results.append({
                    "code": code,
                    "name": topic.title,
                    "count": count,
                })

        return Response(results)


# ─────────────────────────────────────────────
# Tashqi server uchun endpointlar
# ─────────────────────────────────────────────

class TestStatsView(APIView):
    """
    Barcha testlar ro'yxati (sahifalab, 8 ta/sahifa)
    GET /api/test-stats/?page=1

    Response:
    {
        "results": [{"code": "TEST001", "name": "...", "count": 87}],
        "current_page": 1,
        "total_pages": 4,
        "total": 30
    }
    """
    PAGE_SIZE = 8

    def get(self, request):
        from django.core.paginator import Paginator
        from django.db.models import Count

        try:
            page_num = max(1, int(request.query_params.get("page", 1)))
        except (ValueError, TypeError):
            page_num = 1

        # Har bir test_code uchun distinct studentlar soni
        test_stats = (
            Task.objects
            .filter(task_type='test')
            .exclude(test_code__isnull=True)
            .exclude(test_code='')
            .values('test_code')
            .annotate(count=Count('student', distinct=True))
            .order_by('test_code')
        )

        paginator = Paginator(test_stats, self.PAGE_SIZE)
        page = paginator.get_page(page_num)

        results = []
        for item in page.object_list:
            tc = item['test_code']
            topic = Topic.objects.filter(correct_answers__has_key=tc).first()
            name = topic.title if topic else tc
            results.append({
                "code": tc,
                "name": name,
                "count": item['count'],
            })

        return Response({
            "results": results,
            "current_page": page_num,
            "total_pages": paginator.num_pages,
            "total": paginator.count,
        })


class TestResultsJSONView(APIView):
    """
    Bitta test natijalari (fan_ball, ped_ball, umumiy_ball bilan)
    GET /api/test-results-json/<test_code>/

    Response:
    {
        "code": "TEST001",
        "name": "Matematika - Mart 2025",
        "total_questions": 50,
        "results": [
            {"first_name": "Ali", "last_name": "Valiyev",
             "fan_ball": 52, "ped_ball": 20, "umumiy_ball": 72}
        ]
    }
    """

    def _parse_correct(self, correct_str):
        """Admin to'g'ri javoblar satrini listga aylantirish"""
        import re
        correct = correct_str.lower().strip()
        result = []
        has_numbers = bool(re.search(r'\d', correct))
        if has_numbers:
            for match in re.finditer(r'\d+([a-zx]+)', correct):
                letters = match.group(1)
                result.append(['x'] if letters == 'x' else list(letters))
        elif re.match(r'^[a-zx]+$', correct):
            result = [[ch] for ch in correct]
        else:
            filtered = ''.join(ch for ch in correct if ch.isalpha() or ch == 'x')
            result = [[ch] for ch in filtered]
        return result

    def _parse_student(self, answer_str):
        """Student javoblar satrini listga aylantirish"""
        import re
        user = answer_str.lower().strip()
        has_numbers = bool(re.search(r'\d', user))
        if has_numbers:
            return [m.group(1) for m in re.finditer(r'\d+([a-zx])', user)]
        filtered = ''.join(ch for ch in user if ch.isalpha() or ch == 'x')
        return list(filtered)

    def get(self, request, test_code):
        # Bu test_code ga ega topic ni topish
        topic = Topic.objects.filter(correct_answers__has_key=test_code).first()
        if not topic:
            return Response({"error": "Test topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        correct_str = topic.correct_answers.get(test_code, "")
        correct_list = self._parse_correct(correct_str) if correct_str else []
        total_questions = len(correct_list)

        tasks = (
            Task.objects
            .filter(test_code=test_code, task_type='test')
            .select_related('student')
        )

        results = []
        for task in tasks:
            name_parts = (task.student.full_name or "").strip().split()
            first_name = name_parts[0] if name_parts else "-"
            last_name = " ".join(name_parts[1:]) if len(name_parts) > 1 else "-"

            fan_ball = 0
            ped_ball = 0

            if task.test_answers and correct_list:
                student_list = self._parse_student(task.test_answers)
                if len(student_list) == len(correct_list):
                    for i, (s_ans, c_ans) in enumerate(zip(student_list, correct_list)):
                        if s_ans in c_ans:
                            if i < 35:      # 1-35 → Fan bloki
                                fan_ball += 2
                            else:           # 36-50 → Ped bloki
                                ped_ball += 2
                else:
                    # Javoblar soni mos kelmasa — grade dan foydalanamiz
                    fan_ball = (task.grade or 0) * 2
            else:
                fan_ball = (task.grade or 0) * 2

            results.append({
                "first_name": first_name,
                "last_name": last_name,
                "fan_ball": fan_ball,
                "ped_ball": ped_ball,
                "umumiy_ball": fan_ball + ped_ball,
                "created_at": task.submitted_at,
            })

        return Response({
            "code": test_code,
            "name": topic.title,
            "total_questions": total_questions,
            "results": results,
        })


# ─────────────────────────────────────────────
# Tanga tizimi endpointlari
# ─────────────────────────────────────────────

class LeaderboardView(APIView):
    """
    Kurs bo'yicha reyting (top 600, tanga bo'yicha)
    GET /api/coins/leaderboard/?course_id=1&telegram_id=xxx
    GET /api/coins/leaderboard/?course_id=1&telegram_id=xxx&year=2026&month=6  (shu oy bo'yicha reyting)

    Response:
    {
        "top10": [{rank, telegram_id, full_name, total_coins, current_streak, longest_streak}],
        "my_rank": 15,          # null if >600 or not found
        "my_coins": 123,
        "my_streak": 2,
        "my_longest_streak": 5
    }
    """

    def get(self, request):
        from django.db.models import Sum, Q
        from django.db.models.functions import Coalesce
        from .coins import _month_bounds, is_monthly_streak_enabled, _compute_reset_month_coins, compute_month_leaderboard

        course_id = request.query_params.get('course_id')
        telegram_id = request.query_params.get('telegram_id')
        year = request.query_params.get('year')
        month = request.query_params.get('month')

        if not course_id:
            return Response({"error": "course_id kerak"}, status=status.HTTP_400_BAD_REQUEST)

        period = None
        monthly_reset = False
        if year and month:
            year, month = int(year), int(month)
            start, end = _month_bounds(year, month)
            period = (start, end)
            monthly_reset = is_monthly_streak_enabled(year, month)

        if period and monthly_reset:
            # Oylik streak rejimi yoqilgan — bulk (N+1 siz) qayta hisoblanadi
            computed = compute_month_leaderboard(course_id, year, month)

            ranked = []
            for rank, (w, p_coins, p_streak, p_longest) in enumerate(computed, start=1):
                if rank <= 600:
                    ranked.append({
                        "rank": rank,
                        "telegram_id": w.student.telegram_id,
                        "full_name": w.student.full_name,
                        "total_coins": p_coins,
                        "current_streak": p_streak,
                        "longest_streak": p_longest,
                    })
        elif period:
            start, end = period
            wallets = (
                CoinWallet.objects
                .filter(course_id=course_id)
                .select_related('student', 'course')
                .annotate(period_coins=Coalesce(Sum(
                    'transactions__total_coins',
                    filter=Q(transactions__topic__activated_at__gte=start, transactions__topic__activated_at__lt=end)
                ), 0))
                .order_by('-period_coins', '-longest_streak')
            )
            ranked = []
            for rank, w in enumerate(wallets, start=1):
                if rank <= 600:
                    ranked.append({
                        "rank": rank,
                        "telegram_id": w.student.telegram_id,
                        "full_name": w.student.full_name,
                        "total_coins": w.period_coins,
                        "current_streak": w.current_streak,
                        "longest_streak": w.longest_streak,
                    })
        else:
            wallets = (
                CoinWallet.objects
                .filter(course_id=course_id)
                .select_related('student', 'course')
                .order_by('-total_coins', '-longest_streak')
            )
            ranked = []
            for rank, w in enumerate(wallets, start=1):
                if rank <= 600:
                    ranked.append({
                        "rank": rank,
                        "telegram_id": w.student.telegram_id,
                        "full_name": w.student.full_name,
                        "total_coins": w.total_coins,
                        "current_streak": w.current_streak,
                        "longest_streak": w.longest_streak,
                    })

        top10 = ranked[:10]
        show_full = request.query_params.get('full') == '1'

        my_rank = None
        my_coins = 0
        my_streak = 0
        my_longest = 0

        if telegram_id:
            for entry in ranked:
                if entry["telegram_id"] == telegram_id:
                    my_rank = entry["rank"]
                    my_coins = entry["total_coins"]
                    my_streak = entry["current_streak"]
                    my_longest = entry["longest_streak"]
                    break
            # Agar >600 bo'lsa, tangalarini topib qaytaramiz
            if my_rank is None:
                try:
                    student = Student.objects.get(telegram_id=telegram_id)
                    w = CoinWallet.objects.filter(student=student, course_id=course_id).first()
                    if w:
                        if period and monthly_reset:
                            start, end = period
                            my_coins, my_streak, my_longest = _compute_reset_month_coins(w, start, end)
                        elif period:
                            start, end = period
                            my_coins = CoinTransaction.objects.filter(
                                wallet=w, topic__activated_at__gte=start, topic__activated_at__lt=end
                            ).aggregate(s=Sum('total_coins'))['s'] or 0
                            my_streak = w.current_streak
                            my_longest = w.longest_streak
                        else:
                            my_coins = w.total_coins
                            my_streak = w.current_streak
                            my_longest = w.longest_streak
                except Student.DoesNotExist:
                    pass

        response_data = {
            "top10": top10,
            "my_rank": my_rank,
            "my_coins": my_coins,
            "my_streak": my_streak,
            "my_longest_streak": my_longest,
        }
        if show_full:
            response_data["ranked"] = ranked
        return Response(response_data)


class StudentWalletView(APIView):
    """
    Student barcha kurslar bo'yicha hamyonini ko'rish
    GET /api/coins/my/?telegram_id=xxx
    GET /api/coins/my/?telegram_id=xxx&year=2026&month=6  (faqat shu oyda yig'ilgan tanga)
    """

    def get(self, request):
        from .coins import get_month_period_data, is_monthly_streak_enabled

        telegram_id = request.query_params.get('telegram_id')
        if not telegram_id:
            return Response({"error": "telegram_id kerak"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            student = Student.objects.get(telegram_id=telegram_id)
        except Student.DoesNotExist:
            return Response({"error": "Student topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        year = request.query_params.get('year')
        month = request.query_params.get('month')
        if year and month:
            year, month = int(year), int(month)

        wallets = CoinWallet.objects.filter(student=student).select_related('course')
        result = []
        period_total = 0
        for w in wallets:
            entry = {
                "course_id": w.course.id,
                "course_name": w.course.name,
                "total_coins": w.total_coins,
                "current_streak": w.current_streak,
                "longest_streak": w.longest_streak,
            }
            if year and month:
                data = get_month_period_data(w, year, month)
                entry["period_coins"] = data['period_coins']
                entry["period_streak"] = data['streak']
                entry["period_longest_streak"] = data['longest_streak']
                period_total += data['period_coins']
            result.append(entry)

        response = {
            "full_name": student.full_name,
            "wallets": result,
        }
        if year and month:
            response["period_total"] = period_total
            response["monthly_reset_enabled"] = is_monthly_streak_enabled(year, month)
        return Response(response)


class CoinMonthsView(APIView):
    """
    Kurs bo'yicha tanga tranzaksiyalari mavjud oylar ro'yxati (reyting filter uchun)
    GET /api/coins/months/?course_id=1
    Response: {"months": [{"year": 2026, "month": 8}, {"year": 2026, "month": 7}, ...]}  (DESC)
    """

    def get(self, request):
        course_id = request.query_params.get('course_id')
        if not course_id:
            return Response({"error": "course_id kerak"}, status=status.HTTP_400_BAD_REQUEST)

        dates = CoinTransaction.objects.filter(
            wallet__course_id=course_id
        ).dates('topic__activated_at', 'month', order='DESC')

        return Response({"months": [{"year": d.year, "month": d.month} for d in dates]})


class AdminLeaderboardView(APIView):
    """
    Admin uchun filtrlangan reyting
    GET /api/coins/admin-leaderboard/?course_id=1&from=2026-01-01&to=2026-05-06&sort=coins|streak
    """

    def get(self, request):
        from django.db.models import Sum, Max
        from django.utils.dateparse import parse_date
        import pytz

        course_id = request.query_params.get('course_id')
        sort_by = request.query_params.get('sort', 'coins')  # coins | streak
        from_date_str = request.query_params.get('from')
        to_date_str = request.query_params.get('to')

        if not course_id:
            return Response({"error": "course_id kerak"}, status=status.HTTP_400_BAD_REQUEST)

        local_tz = pytz.timezone('Asia/Tashkent')

        # Sana filtri (mavzu qachon faollashtirilgani bo'yicha)
        tx_filter = {'wallet__course_id': course_id}
        if from_date_str:
            fd = parse_date(from_date_str)
            if fd:
                from datetime import datetime
                tx_filter['topic__activated_at__gte'] = local_tz.localize(
                    datetime.combine(fd, datetime.min.time())
                )
        if to_date_str:
            td = parse_date(to_date_str)
            if td:
                from datetime import datetime
                tx_filter['topic__activated_at__lte'] = local_tz.localize(
                    datetime.combine(td, datetime.max.time())
                )

        # Sana oralig'idagi yig'ilgan tanga yoki streak bo'yicha saralash
        if sort_by == 'streak':
            # Eng uzun streak bo'yicha (all-time, walletdan)
            wallets = (
                CoinWallet.objects
                .filter(course_id=course_id)
                .select_related('student')
                .order_by('-longest_streak', '-total_coins')
            )
            results = []
            for rank, w in enumerate(wallets[:50], start=1):
                results.append({
                    "rank": rank,
                    "telegram_id": w.student.telegram_id,
                    "full_name": w.student.full_name,
                    "total_coins": w.total_coins,
                    "longest_streak": w.longest_streak,
                    "current_streak": w.current_streak,
                })
        else:
            # Tanlangan davr ichida eng ko'p tanga
            from django.db.models import Sum
            tx_agg = (
                CoinTransaction.objects
                .filter(**tx_filter)
                .values('wallet__student__telegram_id', 'wallet__student__full_name', 'wallet__id')
                .annotate(period_coins=Sum('total_coins'), max_streak=Max('streak_after'))
                .order_by('-period_coins')
            )
            results = []
            for rank, row in enumerate(tx_agg[:50], start=1):
                results.append({
                    "rank": rank,
                    "telegram_id": row['wallet__student__telegram_id'],
                    "full_name": row['wallet__student__full_name'],
                    "period_coins": row['period_coins'],
                    "max_streak_in_period": row['max_streak'],
                })

        return Response({"results": results, "sort_by": sort_by})


# ─── Davomat ───────────────────────────────────────────────────────────────────

class AttendanceSessionCreateView(APIView):
    """
    Admin davomat sessiyasi ochadi
    POST /api/attendance/session/
    Body: { "code": "3847", "expires_at": "2026-05-16T15:00:00", "created_by": "1811507184" }
    """
    permission_classes = [AllowAny]

    def post(self, request):
        code = request.data.get("code", "").strip()
        expires_at = request.data.get("expires_at")
        created_by = request.data.get("created_by", "")

        if not code or not expires_at:
            return Response({"error": "code va expires_at majburiy"}, status=status.HTTP_400_BAD_REQUEST)

        # Oldingi aktiv sessiyalarni o'chirish (faqat shu adminniki)
        AttendanceSession.objects.filter(created_by=created_by, is_active=True).update(is_active=False)

        session = AttendanceSession.objects.create(
            code=code,
            expires_at=expires_at,
            created_by=created_by,
            is_active=True,
        )
        return Response({"id": session.id, "code": session.code, "expires_at": session.expires_at}, status=status.HTTP_201_CREATED)


class AttendanceMarkView(APIView):
    """
    Talaba davomat qo'yadi
    POST /api/attendance/mark/
    Body: { "telegram_id": "123456789", "code": "3847" }
    """
    permission_classes = [AllowAny]

    def post(self, request):
        from django.utils import timezone

        telegram_id = str(request.data.get("telegram_id", "")).strip()
        code = str(request.data.get("code", "")).strip()

        if not telegram_id or not code:
            return Response({"error": "telegram_id va code majburiy"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            student = Student.objects.only("id").get(telegram_id=telegram_id)
        except Student.DoesNotExist:
            return Response({"error": "Talaba topilmadi"}, status=status.HTTP_404_NOT_FOUND)

        # Aktiv va muddati o'tmagan sessiyani topish
        session = AttendanceSession.objects.only("id", "created_at").filter(
            code=code,
            is_active=True,
            expires_at__gt=timezone.now(),
        ).first()

        if not session:
            return Response({"error": "Kod noto'g'ri yoki muddati tugagan"}, status=status.HTTP_400_BAD_REQUEST)

        # Takroriy tasdiq + poyga-xavfsiz: ko'p talaba bir vaqtda (yoki bitta
        # talaba tez ikki marta) yuborganda exists()+create() poygasi
        # unique_together(student, session) bo'yicha IntegrityError (500) berardi,
        # bu bot tomonida "Kod noto'g'ri" bo'lib ko'rinardi. get_or_create atomik —
        # ikkinchi so'rov 500 emas, 409 oladi.
        attendance, created = Attendance.objects.get_or_create(student=student, session=session)
        if not created:
            return Response({"error": "already_marked"}, status=status.HTTP_409_CONFLICT)

        return Response({"ok": True, "session_date": session.created_at.strftime("%d.%m.%Y")}, status=status.HTTP_201_CREATED)


class AttendanceCSVView(APIView):
    """
    Haftalik davomat CSV hisobot
    GET /api/attendance/csv/?from=2026-05-10&to=2026-05-16
    """
    permission_classes = [AllowAny]

    def get(self, request):
        import csv
        from django.utils import timezone
        from datetime import datetime
        import io

        from_str = request.query_params.get("from")
        to_str = request.query_params.get("to")

        try:
            import pytz
            tz = pytz.timezone("Asia/Tashkent")
            from_dt = tz.localize(datetime.strptime(from_str, "%Y-%m-%d").replace(hour=0, minute=0, second=0))
            to_dt = tz.localize(datetime.strptime(to_str, "%Y-%m-%d").replace(hour=23, minute=59, second=59))
        except Exception:
            return Response({"error": "from va to parametrlari kerak (YYYY-MM-DD)"}, status=status.HTTP_400_BAD_REQUEST)

        sessions = list(
            AttendanceSession.objects.filter(
                created_at__gte=from_dt,
                created_at__lte=to_dt,
            ).order_by("created_at")
        )

        # Barcha davomatlarni bir so'rovda olish
        attendances = Attendance.objects.filter(
            session__in=sessions
        ).select_related("student").values("student_id", "session_id")

        # (student_id, session_id) set
        marked_set = {(a["student_id"], a["session_id"]) for a in attendances}

        # Guruhi bor barcha studentlar (kelgan-kelmaganidan qatʼi nazar)
        students = list(Student.objects.filter(groups__isnull=False).distinct().order_by("full_name"))

        output = io.StringIO()
        # UTF-8 BOM — Excel uchun
        output.write("﻿")
        writer = csv.writer(output)

        # Sarlavha
        session_labels = [s.created_at.astimezone(tz).strftime("%d.%m") for s in sessions]
        writer.writerow(["Ism Familya", "Telefon"] + session_labels + ["Jami"])

        for student in students:
            row = [student.full_name, student.phone or "—"]
            count = 0
            for s in sessions:
                if (student.id, s.id) in marked_set:
                    row.append("✅")
                    count += 1
                else:
                    row.append("❌")
            row.append(f"{count}/{len(sessions)}")
            writer.writerow(row)

        csv_bytes = output.getvalue().encode("utf-8")
        response = HttpResponse(csv_bytes, content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="davomat_{from_str}_{to_str}.csv"'
        return response
