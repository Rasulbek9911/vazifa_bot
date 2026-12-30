from django.contrib import admin
from django.contrib import messages
from django.template.response import TemplateResponse
from django import forms
from django.db.models import Avg, Count, Q
from django.http import HttpResponse
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import User
import csv
from .models import (
    Course, Group, Student, Topic, Task, AttendanceSession, Attendance, FollowUp,
    OperatorProfile, StaffTelegram, TeacherProfile, HelpTask, SupportMessage, PayRate, WorkLog,
    CoinWallet, CoinTransaction, ExamCheck,
    PaymentIntent, CoursePaymeTransaction, CourseClickTransaction, CourseMembership,
)


class CourseAdmin(admin.ModelAdmin):
    list_display = ('name', 'code', 'task_type', 'registration_strategy', 'payment_mode', 'has_assignments', 'admin_telegram_id', 'is_active', 'registration_open', 'support_enabled', 'created_at')
    list_filter = ('task_type', 'registration_strategy', 'payment_mode', 'has_assignments', 'is_active', 'registration_open', 'support_enabled')
    search_fields = ('name', 'code', 'admin_telegram_id')
    readonly_fields = ('created_at',)

    fieldsets = (
        ('Asosiy ma`lumotlar', {
            'fields': ('name', 'code', 'task_type', 'registration_strategy', 'has_assignments', 'admin_telegram_id', 'is_active', 'registration_open', 'support_enabled')
        }),
        ("To'lov (bot orqali Payme/Click)", {
            'fields': ('payment_mode', 'start_date', 'end_date', 'channel_telegram_id', 'channel_invite_link'),
            'description': "start_date/end_date kunlik narxni hisoblashda ishlatiladi (end_date taxminiy "
                            "qo'yiladi, kurs oxiriga yaqin aniq sanaga tahrirlanadi).",
        }),
        ('Qo`shimcha', {
            'fields': ('created_at',)
        }),
    )


class PaymentIntentAdmin(admin.ModelAdmin):
    list_display = ('id', 'plan', 'amount', 'status', 'created_at')
    list_filter = ('status',)
    search_fields = ('plan__student__full_name', 'plan__student__telegram_id')
    readonly_fields = ('created_at',)


class CoursePaymeTransactionAdmin(admin.ModelAdmin):
    list_display = ('payme_id', 'intent', 'amount', 'state', 'created_at')
    list_filter = ('state',)
    search_fields = ('payme_id',)


class CourseClickTransactionAdmin(admin.ModelAdmin):
    list_display = ('click_trans_id', 'intent', 'amount', 'state', 'created_at')
    list_filter = ('state',)
    search_fields = ('click_trans_id', 'click_paydoc_id')


class CourseMembershipAdmin(admin.ModelAdmin):
    list_display = ('student', 'course', 'status', 'group_joined_at', 'channel_joined_at', 'updated_at')
    list_filter = ('status', 'course')
    search_fields = ('student__full_name', 'student__telegram_id')


class AddPointsForm(forms.Form):
    points = forms.IntegerField(
        label='Qo\'shmoqchi bo\'lgan ball',
        min_value=1,
        max_value=35,
        initial=5,
        help_text='1 dan 35 gacha ball qo\'shishingiz mumkin'
    )


class SubtractPointsForm(forms.Form):
    points = forms.IntegerField(
        label='Ayirmoqchi bo\'lgan ball',
        min_value=1,
        max_value=35,
        initial=5,
        help_text='1 dan 35 gacha ball ayirishingiz mumkin'
    )


class GroupAdmin(admin.ModelAdmin):
    list_display = ('id','name', 'course', 'target_role', 'score_min', 'score_max', 'max_students', 'is_full', 'telegram_group_id')
    list_filter = ('course', 'target_role', 'is_full')
    search_fields = ('name',)
    actions = ['export_group_rating_csv']
    
    def export_group_rating_csv(self, request, queryset):
        """
        Tanlangan guruh(lar)dagi studentlarning reytingini CSV faylga eksport qiladi.
        O'rtacha ball bo'yicha kamayish tartibida.
        """
        if not queryset.exists():
            self.message_user(request, "Hech qanday guruh tanlanmadi!", messages.ERROR)
            return
        
        # Barcha tanlangan guruhlardagi studentlar
        all_students_data = []
        
        for group in queryset:
            # Student groups da shu guruhga tegishli bo'lishi mumkin
            students = Student.objects.filter(Q(groups=group)).distinct()
            
            # Guruh course ga qarab task_type ni aniqlash
            task_type = group.course.task_type if group.course else 'test'
            
            for student in students:
                # Student barcha testlari yoki vazifalari
                tasks = Task.objects.filter(
                    student=student,
                    task_type=task_type,
                    grade__isnull=False
                )
                
                if not tasks.exists():
                    continue
                
                # O'rtacha ball
                avg_grade = tasks.aggregate(avg=Avg('grade'))['avg']
                total_tasks = tasks.count()
                total_score = sum(task.grade for task in tasks)
                
                all_students_data.append({
                    'student': student,
                    'group': group,
                    'avg_grade': round(avg_grade, 2) if avg_grade else 0,
                    'total_tasks': total_tasks,
                    'total_score': total_score,
                })
        
        # O'rtacha ball bo'yicha kamayish tartibida
        all_students_data.sort(key=lambda x: x['avg_grade'], reverse=True)
        
        # CSV yaratish
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        group_names = '_'.join([g.name.replace(' ', '_') for g in queryset[:3]])
        filename = f'reyting_{group_names}.csv'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        # UTF-8 BOM
        response.write('\ufeff')
        
        writer = csv.writer(response)
        
        # Header
        writer.writerow([
            '№',
            'F.I.Sh',
            'Guruh',
            "O'rtacha ball",
            'Testlar soni',
            'Jami ball'
        ])
        
        # Ma'lumotlar
        for idx, data in enumerate(all_students_data, start=1):
            student = data['student']
            writer.writerow([
                idx,
                student.full_name,
                data['group'].name,
                data['avg_grade'],
                data['total_tasks'],
                data['total_score'],
            ])
        
        self.message_user(
            request,
            f"✅ {len(all_students_data)} ta studentning reytingi eksport qilindi!",
            messages.SUCCESS
        )
        
        return response
    
    export_group_rating_csv.short_description = "Tanlangan guruhlar bo'yicha reyting (CSV)"


class StudentAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'telegram_id', 'get_groups', 'get_courses', 'role')
    search_fields = ('full_name', 'telegram_id')
    list_filter = ('groups', 'registered_course', 'role')

    def get_groups(self, obj):
        """Barcha guruhlarni ko'rsatish"""
        all_groups = obj.get_all_groups()
        if all_groups:
            return ", ".join([g.name for g in all_groups])
        return "N/A"
    get_groups.short_description = 'Guruhlar'

    def get_courses(self, obj):
        """Studentning barcha guruhlaridan kelib chiqib, HAQIQIY (joriy) kurslar ro'yxatini ko'rsatadi.
        Diqqat: 'registered_course' faqat ro'yxatdan o'tishdagi bitta kurs — student keyinchalik
        boshqa guruh(lar)ga qo'shilsa, u yerda yangilanmaydi, shu sabab bu yerda ishlatilmaydi."""
        all_groups = obj.get_all_groups()
        course_names = sorted({g.course.name for g in all_groups if g.course})
        if course_names:
            return ", ".join(course_names)
        return "N/A"
    get_courses.short_description = 'Kurslar (joriy)'


class TaskAdmin(admin.ModelAdmin):
    list_display = ('student', 'topic', 'task_type', 'get_course', 'grade', 'submitted_at')
    search_fields = ('student__full_name', 'student__telegram_id', 'topic__title')
    list_filter = ('topic__title', 'topic__course', 'task_type')
    actions = ['add_custom_points_to_tests', 'subtract_custom_points_from_tests']
    
    def get_course(self, obj):
        """Task mavzusi kursini qaytaradi"""
        return obj.topic.course.name if obj.topic.course else obj.course_type
    get_course.short_description = 'Kurs'
    get_course.admin_order_field = 'topic__course__name'

    def delete_model(self, request, obj):
        from .coins import reverse_task_coins
        reverse_task_coins(obj)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        from .coins import reverse_task_coins
        for obj in queryset:
            reverse_task_coins(obj)
        super().delete_queryset(request, queryset)

    def add_custom_points_to_tests(self, request, queryset):
        """
        Tanlangan test natijalariga o'zingiz kiritgan ball qo'shadi.
        Faqat test turida va grade mavjud bo'lgan tasklarga amal qiladi.
        """
        if 'apply' in request.POST:
            form = AddPointsForm(request.POST)
            
            if form.is_valid():
                points = form.cleaned_data['points']
                updated_count = 0
                skipped_count = 0
                
                for task in queryset:
                    # Faqat test turida va grade mavjud bo'lgan tasklar
                    if task.task_type != 'test' or task.grade is None:
                        skipped_count += 1
                        continue
                    
                    # Mavzudan maksimal ballni olish
                    topic = task.topic
                    max_grade = 35  # Default maksimal ball
                    
                    if topic.correct_answers:
                        # correct_answers ichidagi birinchi test kodini topish
                        for test_code, answers in topic.correct_answers.items():
                            if isinstance(answers, str) and len(answers) > 0:
                                max_grade = min(len(answers), 35)  # 35 dan oshmasin
                                break
                    
                    # Yangi ball = hozirgi ball + points, lekin max_grade dan oshmasin
                    new_grade = min(task.grade + points, max_grade)
                    
                    if new_grade != task.grade:
                        task.grade = new_grade
                        task.save()
                        updated_count += 1
                    else:
                        skipped_count += 1
                
                self.message_user(
                    request,
                    f"{updated_count} ta test natijasi yangilandi (+{points} ball). "
                    f"{skipped_count} ta task o'tkazildi (test emas yoki maksimal ballda).",
                    messages.SUCCESS
                )
                return None
        
        form = AddPointsForm()
        
        context = {
            'title': 'Testlarga ball qo\'shish',
            'queryset': queryset,
            'form': form,
            'action_checkbox_name': admin.helpers.ACTION_CHECKBOX_NAME,
        }
        
        return TemplateResponse(
            request,
            'admin/add_points_confirmation.html',
            context
        )
    
    add_custom_points_to_tests.short_description = "Tanlangan testlarga ball qo'shish"
    
    def subtract_custom_points_from_tests(self, request, queryset):
        """
        Tanlangan test natijalaridan o'zingiz kiritgan ball ayiradi.
        Faqat test turida va grade mavjud bo'lgan tasklarga amal qiladi.
        """
        if 'apply' in request.POST:
            form = SubtractPointsForm(request.POST)
            
            if form.is_valid():
                points = form.cleaned_data['points']
                updated_count = 0
                skipped_count = 0
                
                for task in queryset:
                    # Faqat test turida va grade mavjud bo'lgan tasklar
                    if task.task_type != 'test' or task.grade is None:
                        skipped_count += 1
                        continue
                    
                    # Yangi ball = hozirgi ball - points, lekin 0 dan kam bo'lmasin
                    new_grade = max(task.grade - points, 0)
                    
                    if new_grade != task.grade:
                        task.grade = new_grade
                        task.save()
                        updated_count += 1
                    else:
                        skipped_count += 1
                
                self.message_user(
                    request,
                    f"{updated_count} ta test natijasi yangilandi (-{points} ball). "
                    f"{skipped_count} ta task o'tkazildi (test emas yoki 0 da).",
                    messages.SUCCESS
                )
                return None
        
        form = SubtractPointsForm()
        
        context = {
            'title': 'Testlardan ball ayirish',
            'queryset': queryset,
            'form': form,
            'action_checkbox_name': admin.helpers.ACTION_CHECKBOX_NAME,
        }
        
        return TemplateResponse(
            request,
            'admin/subtract_points_confirmation.html',
            context
        )
    
    subtract_custom_points_from_tests.short_description = "Tanlangan testlardan ball ayirish"


class TopicAdmin(admin.ModelAdmin):
    list_display = ('title', 'course', 'is_active', 'activated_at', 'rating_month_override', 'show_detailed_results', 'sinov_kodi', 'deadline', 'created_at')
    list_filter = ('course', 'is_active', 'show_detailed_results')
    search_fields = ('title', 'sinov_kodi')
    list_editable = ('show_detailed_results', 'sinov_kodi')
    actions = ['export_detailed_rating_csv']
    
    def export_detailed_rating_csv(self, request, queryset):
        """
        Tanlangan topiklar bo'yicha har bir topic uchun alohida natijalar va umumiy o'rtacha ball.
        O'rtacha ball bo'yicha kamayish tartibida.
        """
        if not queryset.exists():
            self.message_user(request, "Hech qanday topik tanlanmadi!", messages.ERROR)
            return
        
        first_topic = queryset.first()
        course = first_topic.course
        
        if not course:
            self.message_user(request, "Topiklar kursga bog'lanmagan!", messages.ERROR)
            return
        
        # Barcha tanlangan topiklar bir xil course da ekanini tekshirish
        if not all(topic.course_id == course.id for topic in queryset):
            self.message_user(
                request, 
                "Iltimos, faqat bir xil kursdan topiklar tanlang!",
                messages.ERROR
            )
            return
        
        # FAQAT TANLANGAN topiklarni olish
        all_topics = queryset.order_by('created_at')
        topic_ids = [topic.id for topic in all_topics]
        topics_dict = {topic.id: topic for topic in all_topics}
        
        # Course dan task_type ni olish
        task_type = course.task_type
        
        # OPTIMIZATSIYA: Barcha tasklarni bir marta olish
        all_tasks = Task.objects.filter(
            topic_id__in=topic_ids,
            task_type=task_type,
            grade__isnull=False
        ).select_related('student').order_by('student_id', 'topic_id')
        
        # Tasklarni student va topic bo'yicha guruhlash
        students_data = {}
        
        for task in all_tasks:
            student_id = task.student.id
            topic_id = task.topic_id

            if student_id not in students_data:
                students_data[student_id] = {
                    'student': task.student,
                    'topics': {},
                    'total_score': 0,
                    'total_tasks': 0,
                }

            # Har bir student+topic kombinatsiyasi uchun faqat birinchi taskni olish
            if topic_id not in students_data[student_id]['topics']:
                students_data[student_id]['topics'][topic_id] = {
                    'grade': task.grade,
                    'submitted_at': task.submitted_at,
                }
                students_data[student_id]['total_score'] += task.grade
                students_data[student_id]['total_tasks'] += 1
        
        # Har bir studentga barcha topiklarni qo'shish (topshirmagan topiklar None bo'ladi)
        total_topics_count = len(topic_ids)
        for student_id in students_data:
            for topic_id in topic_ids:
                if topic_id not in students_data[student_id]['topics']:
                    students_data[student_id]['topics'][topic_id] = None  # topshirmagan
            
            # O'rtacha ball - barcha active mavzular soniga bo'lish
            if total_topics_count > 0:
                students_data[student_id]['avg_grade'] = round(
                    students_data[student_id]['total_score'] / total_topics_count, 2
                )
            else:
                students_data[student_id]['avg_grade'] = 0
        
        # O'rtacha ball bo'yicha kamayish tartibida saralash
        sorted_students = sorted(
            students_data.values(),
            key=lambda x: x['avg_grade'],
            reverse=True
        )
        
        # Agar hech qanday student topilmasa
        if not sorted_students:
            task_type_name = "mock test" if task_type == "assignment" else "test"
            self.message_user(
                request,
                f"⚠️ {course.name} kursida {task_type_name} topshirgan studentlar topilmadi!",
                messages.WARNING
            )
            return
        
        # CSV yaratish
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        course_name = course.name.replace(' ', '_')
        filename = f'reyting_detallari_{course_name}.csv'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        # UTF-8 BOM
        response.write('\ufeff')
        
        writer = csv.writer(response)
        
        # Header - har bir topic uchun ball va vaqt ustunlari
        header = ['№', 'F.I.Sh', 'Guruh']
        for topic_id in topic_ids:
            topic = topics_dict[topic_id]
            header.append(f"{topic.title} (ball)")
            header.append(f"{topic.title} (vaqt)")

        # Task type ga qarab label
        tasks_label = "Vazifalar soni" if task_type == "assignment" else "Testlar soni"
        header.extend(["O'rtacha ball", tasks_label])

        writer.writerow(header)

        # Ma'lumotlar
        for idx, data in enumerate(sorted_students, start=1):
            student = data['student']
            # Studentning birinchi guruhini olish (ko'p guruh boʻlishi mumkin)
            first_group = student.groups.first()
            row = [
                idx,
                student.full_name,
                first_group.name if first_group else "Yo'q",
            ]

            # Har bir topic bo'yicha ball va vaqt
            for topic_id in topic_ids:
                topic_data = data['topics'].get(topic_id)
                if topic_data is None:
                    row.append('-')
                    row.append('-')
                else:
                    row.append(topic_data['grade'])
                    submitted = topic_data['submitted_at']
                    row.append(submitted.strftime('%d.%m.%Y %H:%M') if submitted else '-')

            # O'rtacha va jami
            row.append(data['avg_grade'])
            row.append(data['total_tasks'])
            
            writer.writerow(row)
        
        self.message_user(
            request,
            f"✅ {len(sorted_students)} ta studentning batafsil reytingi eksport qilindi!",
            messages.SUCCESS
        )
        
        return response
    
    export_detailed_rating_csv.short_description = "Tanlangan topiklar bo'yicha batafsil reyting (har bir topic alohida)"
    
    def export_rating_csv(self, request, queryset):
        """
        Tanlangan topiklar bo'yicha studentlarning reytingini CSV faylga eksport qiladi.
        O'rtacha ball bo'yicha kamayish tartibida.
        """
        # Course ni aniqlash (birinchi topikdan)
        if not queryset.exists():
            self.message_user(request, "Hech qanday topik tanlanmadi!", messages.ERROR)
            return
        
        first_topic = queryset.first()
        course = first_topic.course
        
        if not course:
            self.message_user(request, "Topiklar kursga bog'lanmagan!", messages.ERROR)
            return
        
        # Barcha tanlangan topiklar bir xil course da ekanini tekshirish
        if not all(topic.course_id == course.id for topic in queryset):
            self.message_user(
                request, 
                "Iltimos, faqat bir xil kursdan topiklar tanlang!",
                messages.ERROR
            )
            return
        
        # Tanlangan topiklarning ID lari
        topic_ids = list(queryset.values_list('id', flat=True))
        
        # Course dan task_type ni olish
        task_type = course.task_type
        
        # Studentlarni va ularning o'rtacha ballini hisoblash
        students_data = []
        students = Student.objects.filter(
            tasks__topic_id__in=topic_ids,
            tasks__task_type=task_type
        ).distinct()
        
        for student in students:
            # Shu studentning tanlangan topiklar bo'yicha tasklar
            tasks = Task.objects.filter(
                student=student,
                topic_id__in=topic_ids,
                task_type=task_type,
                grade__isnull=False
            )
            
            if not tasks.exists():
                continue
            
            # O'rtacha ball va jami tasklar soni
            avg_grade = tasks.aggregate(avg=Avg('grade'))['avg']
            total_tasks = tasks.count()
            total_score = sum(task.grade for task in tasks)
            
            students_data.append({
                'student': student,
                'avg_grade': round(avg_grade, 2) if avg_grade else 0,
                'total_tasks': total_tasks,
                'total_score': total_score,
            })
        
        # O'rtacha ball bo'yicha kamayish tartibida saralash
        students_data.sort(key=lambda x: x['avg_grade'], reverse=True)
        
        # CSV yaratish
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        course_name = course.name.replace(' ', '_')
        filename = f'reyting_{course_name}.csv'
        response['Content-Disposition'] = f'attachment; filename="{filename}"'
        
        # UTF-8 BOM qo'shish (Excel uchun)
        response.write('\ufeff')
        
        writer = csv.writer(response)
        
        # Header
        tasks_label = "Vazifalar soni" if task_type == "assignment" else "Testlar soni"
        writer.writerow([
            '№',
            'F.I.Sh',
            'Guruh',
            "O'rtacha ball",
            tasks_label,
            'Jami ball'
        ])
        
        # Ma'lumotlar
        for idx, data in enumerate(students_data, start=1):
            student = data['student']
            first_group = student.groups.first()
            writer.writerow([
                idx,
                student.full_name,
                first_group.name if first_group else 'Yo\'q',
                data['avg_grade'],
                data['total_tasks'],
                data['total_score'],
            ])
        
        self.message_user(
            request,
            f"✅ {len(students_data)} ta studentning reytingi eksport qilindi!",
            messages.SUCCESS
        )
        
        return response
    
    export_rating_csv.short_description = "Tanlangan topiklar bo'yicha reyting (CSV)"
    
    def add_points_to_topic_tests(self, request, queryset):
        """
        Tanlangan topic(lar)dagi barcha test natijalariga ball qo'shadi.
        """
        if 'apply' in request.POST:
            form = AddPointsForm(request.POST)
            
            if form.is_valid():
                points = form.cleaned_data['points']
                updated_count = 0
                skipped_count = 0
                
                # Barcha tanlangan topiklarni ko'rib chiqish
                for topic in queryset:
                    # Shu topikdagi barcha test tasklar
                    tasks = Task.objects.filter(topic=topic, task_type='test')
                    
                    # Maksimal ballni olish
                    max_grade = 35  # Default
                    if topic.correct_answers:
                        for test_code, answers in topic.correct_answers.items():
                            if isinstance(answers, str) and len(answers) > 0:
                                max_grade = min(len(answers), 35)  # 35 dan oshmasin
                                break
                    
                    for task in tasks:
                        # Faqat grade mavjud bo'lgan (yuborilgan) tasklar
                        if task.grade is None:
                            skipped_count += 1
                            continue
                        
                        # Yangi ball = hozirgi ball + points, lekin max_grade dan oshmasin
                        new_grade = min(task.grade + points, max_grade)
                        
                        if new_grade != task.grade:
                            task.grade = new_grade
                            task.save()
                            updated_count += 1
                        else:
                            skipped_count += 1
                
                self.message_user(
                    request,
                    f"{updated_count} ta test natijasi yangilandi (+{points} ball). "
                    f"{skipped_count} ta task o'tkazildi (yuborilmagan yoki maksimal ballda).",
                    messages.SUCCESS
                )
                return None
        
        form = AddPointsForm()
        
        # Tanlangan topiklarning nomlarini olish
        topic_names = ', '.join([topic.title for topic in queryset])
        
        context = {
            'title': f'Topik testlariga ball qo\'shish',
            'description': f'Siz {queryset.count()} ta topikni tanladingiz: {topic_names}',
            'queryset': queryset,
            'form': form,
            'action_checkbox_name': admin.helpers.ACTION_CHECKBOX_NAME,
        }
        
        return TemplateResponse(
            request,
            'admin/add_points_to_topic_confirmation.html',
            context
        )
    
    add_points_to_topic_tests.short_description = "Bu topiklarning barcha testlariga ball qo'shish"
    
    def subtract_points_from_topic_tests(self, request, queryset):
        """
        Tanlangan topic(lar)dagi barcha test natijalaridan ball ayiradi.
        """
        if 'apply' in request.POST:
            form = SubtractPointsForm(request.POST)
            
            if form.is_valid():
                points = form.cleaned_data['points']
                updated_count = 0
                skipped_count = 0
                
                # Barcha tanlangan topiklarni ko'rib chiqish
                for topic in queryset:
                    # Shu topikdagi barcha test tasklar
                    tasks = Task.objects.filter(topic=topic, task_type='test')
                    
                    for task in tasks:
                        # Faqat grade mavjud bo'lgan (yuborilgan) tasklar
                        if task.grade is None:
                            skipped_count += 1
                            continue
                        
                        # Yangi ball = hozirgi ball - points, lekin 0 dan kam bo'lmasin
                        new_grade = max(task.grade - points, 0)
                        
                        if new_grade != task.grade:
                            task.grade = new_grade
                            task.save()
                            updated_count += 1
                        else:
                            skipped_count += 1
                
                self.message_user(
                    request,
                    f"{updated_count} ta test natijasi yangilandi (-{points} ball). "
                    f"{skipped_count} ta task o'tkazildi (yuborilmagan yoki 0 da).",
                    messages.SUCCESS
                )
                return None
        
        form = SubtractPointsForm()
        
        # Tanlangan topiklarning nomlarini olish
        topic_names = ', '.join([topic.title for topic in queryset])
        
        context = {
            'title': f'Topik testlaridan ball ayirish',
            'description': f'Siz {queryset.count()} ta topikni tanladingiz: {topic_names}',
            'queryset': queryset,
            'form': form,
            'action_checkbox_name': admin.helpers.ACTION_CHECKBOX_NAME,
        }
        
        return TemplateResponse(
            request,
            'admin/subtract_points_from_topic_confirmation.html',
            context
        )
    
    subtract_points_from_topic_tests.short_description = "Bu topiklarning barcha testlaridan ball ayirish"

class AttendanceInline(admin.TabularInline):
    model = Attendance
    extra = 0
    readonly_fields = ('student', 'marked_at')
    can_delete = False


class AttendanceSessionAdmin(admin.ModelAdmin):
    list_display = ('code', 'created_by', 'created_at', 'expires_at', 'is_active', 'attendance_count')
    list_filter = ('is_active',)
    search_fields = ('code', 'created_by')
    readonly_fields = ('created_at',)
    list_editable = ('is_active',)
    ordering = ('-created_at',)
    inlines = [AttendanceInline]
    actions = ['export_attendance_csv']

    def attendance_count(self, obj):
        return obj.attendances.count()
    attendance_count.short_description = 'Qatnashganlar'

    def export_attendance_csv(self, request, queryset):
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = 'attachment; filename="davomat.csv"'
        response.write('﻿')
        writer = csv.writer(response)
        writer.writerow(['Sessiya kodi', 'Sana', 'F.I.Sh', 'Telefon', 'Vaqt'])
        for session in queryset:
            for att in session.attendances.select_related('student').all():
                import pytz
                tz = pytz.timezone('Asia/Tashkent')
                writer.writerow([
                    session.code,
                    session.created_at.astimezone(tz).strftime('%d.%m.%Y'),
                    att.student.full_name,
                    att.student.phone or '—',
                    att.marked_at.astimezone(tz).strftime('%d.%m.%Y %H:%M'),
                ])
        return response
    export_attendance_csv.short_description = 'Tanlangan sessiyalar davomatini CSV yuklab olish'


class AttendanceAdmin(admin.ModelAdmin):
    list_display = ('student', 'session_code', 'session_date', 'marked_at')
    list_filter = ('session__created_at',)
    search_fields = ('student__full_name', 'student__telegram_id', 'session__code')
    readonly_fields = ('student', 'session', 'marked_at')
    ordering = ('-marked_at',)

    def session_code(self, obj):
        return obj.session.code
    session_code.short_description = 'Sessiya kodi'

    def session_date(self, obj):
        import pytz
        tz = pytz.timezone('Asia/Tashkent')
        return obj.session.created_at.astimezone(tz).strftime('%d.%m.%Y')
    session_date.short_description = 'Dars sanasi'


class FollowUpAdmin(admin.ModelAdmin):
    list_display = ('student', 'called_at', 'note', 'updated_at')
    list_filter = ('called_at',)
    search_fields = ('student__full_name', 'student__telegram_id')
    readonly_fields = ('created_at', 'updated_at')
    ordering = ('-called_at',)


class ExamCheckAdmin(admin.ModelAdmin):
    list_display = ('student', 'course', 'took_exam', 'passed', 'asked_by', 'asked_at')
    list_filter = ('course', 'took_exam', 'passed')
    search_fields = ('student__full_name', 'student__telegram_id')
    readonly_fields = ('created_at', 'updated_at')
    ordering = ('-updated_at',)


class CoinTransactionInline(admin.TabularInline):
    model = CoinTransaction
    extra = 0
    readonly_fields = ('topic', 'task_type', 'result_coins', 'streak_coins', 'total_coins', 'streak_after', 'deadline_penalty', 'created_at')
    can_delete = False
    ordering = ('-created_at',)


class CoinWalletAdmin(admin.ModelAdmin):
    list_display = ('student', 'course', 'total_coins', 'current_streak', 'longest_streak', 'last_topic', 'last_submitted_at', 'updated_at')
    list_filter = ('course',)
    search_fields = ('student__full_name', 'student__telegram_id')
    readonly_fields = ('updated_at',)
    ordering = ('-total_coins',)
    inlines = [CoinTransactionInline]


class CoinTransactionAdmin(admin.ModelAdmin):
    list_display = ('wallet', 'topic', 'task_type', 'result_coins', 'streak_coins', 'total_coins', 'streak_after', 'deadline_penalty', 'created_at')
    list_filter = ('task_type', 'deadline_penalty', 'topic__course')
    search_fields = ('wallet__student__full_name', 'wallet__student__telegram_id', 'topic__title')
    readonly_fields = ('created_at',)
    ordering = ('-created_at',)


class OperatorProfileInline(admin.StackedInline):
    model = OperatorProfile
    can_delete = False
    verbose_name = "Operator sozlamalari"
    verbose_name_plural = "Operator sozlamalari"
    filter_horizontal = ('assigned_groups',)

    def get_queryset(self, request):
        return super().get_queryset(request).prefetch_related('assigned_groups')


class CustomUserAdmin(UserAdmin):
    inlines = [OperatorProfileInline]

    def get_inline_instances(self, request, obj=None):
        if not obj:
            return []
        return super().get_inline_instances(request, obj)


admin.site.unregister(User)
admin.site.register(User, CustomUserAdmin)


@admin.register(StaffTelegram)
class StaffTelegramAdmin(admin.ModelAdmin):
    list_display = ('user', 'telegram_id', 'menu_button_set', 'linked_by', 'linked_at', 'last_login_at')
    search_fields = ('user__username', 'telegram_id')
    readonly_fields = ('linked_at', 'last_login_at')


@admin.register(TeacherProfile)
class TeacherProfileAdmin(admin.ModelAdmin):
    list_display = ('user',)
    filter_horizontal = ('operators',)


@admin.register(HelpTask)
class HelpTaskAdmin(admin.ModelAdmin):
    list_display = ('id', 'student', 'created_by', 'assigned_to', 'status', 'created_at', 'closed_at')
    list_filter = ('status', 'assigned_to')
    search_fields = ('student__full_name', 'student__telegram_id', 'note')
    raw_id_fields = ('student',)


@admin.register(SupportMessage)
class SupportMessageAdmin(admin.ModelAdmin):
    list_display = ('student', 'direction', 'content_type', 'sender', 'delivery', 'is_read', 'created_at')
    list_filter = ('direction', 'content_type', 'delivery', 'is_read')
    search_fields = ('student__full_name', 'student__telegram_id', 'text')
    raw_id_fields = ('student', 'task')


@admin.register(PayRate)
class PayRateAdmin(admin.ModelAdmin):
    list_display = ('action', 'amount', 'updated_by', 'updated_at')
    readonly_fields = ('updated_by', 'updated_at')

    def save_model(self, request, obj, form, change):
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(WorkLog)
class WorkLogAdmin(admin.ModelAdmin):
    list_display = ('user', 'action', 'student', 'amount', 'work_date', 'flagged', 'rejected')
    list_filter = ('action', 'flagged', 'rejected', 'user')
    date_hierarchy = 'work_date'
    raw_id_fields = ('student', 'call', 'message', 'task', 'payment')

admin.site.register(Course, CourseAdmin)
admin.site.register(Group, GroupAdmin)
admin.site.register(Student, StudentAdmin)
admin.site.register(Topic, TopicAdmin)
admin.site.register(Task, TaskAdmin)
admin.site.register(AttendanceSession, AttendanceSessionAdmin)
admin.site.register(Attendance, AttendanceAdmin)
admin.site.register(FollowUp, FollowUpAdmin)
admin.site.register(ExamCheck, ExamCheckAdmin)
admin.site.register(CoinWallet, CoinWalletAdmin)
admin.site.register(CoinTransaction, CoinTransactionAdmin)
admin.site.register(PaymentIntent, PaymentIntentAdmin)
admin.site.register(CoursePaymeTransaction, CoursePaymeTransactionAdmin)
admin.site.register(CourseClickTransaction, CourseClickTransactionAdmin)
admin.site.register(CourseMembership, CourseMembershipAdmin)

from .models import CourseChannel  # noqa: E402


@admin.register(CourseChannel)
class CourseChannelAdmin(admin.ModelAdmin):
    list_display = ('course', 'title', 'telegram_id')
    list_filter = ('course',)


from .models import CustomPriceTier  # noqa: E402


@admin.register(CustomPriceTier)
class CustomPriceTierAdmin(admin.ModelAdmin):
    list_display = ('name', 'price', 'is_active')
    list_editable = ('price', 'is_active')


from .models import CourseStream


@admin.register(CourseStream)
class CourseStreamAdmin(admin.ModelAdmin):
    list_display = ('name', 'course', 'price', 'start_date', 'end_date', 'is_active', 'registration_open')
    list_filter = ('course', 'is_active')
