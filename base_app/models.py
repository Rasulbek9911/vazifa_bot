from django.db import models
from django.utils import timezone
from datetime import timedelta
import uuid


class Course(models.Model):
    """Kurs turlari (dinamik boshqarish)"""
    name = models.CharField(
        max_length=100, 
        unique=True, 
        help_text="Kurs nomi (Milliy sertifikat, Attestatsiya, ...)"
    )
    code = models.CharField(
        max_length=50, 
        unique=True, 
        help_text="Kurs kodi (milliy_sert, attestatsiya, ...)"
    )
    task_type = models.CharField(
        max_length=20,
        choices=[('test', 'Test'), ('assignment', 'Mock test')],
        default='test',
        help_text="Bu kursda qanday vazifa topshiriladi"
    )
    admin_telegram_id = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        help_text="Bu kurs uchun mas'ul admin Telegram ID"
    )
    has_assignments = models.BooleanField(
        default=False,
        help_text="Bu kursda 'Mock test' (fayl/rasm) yuborish ham mumkinmi"
    )
    is_active = models.BooleanField(
        default=True,
        help_text="Kurs faolmi"
    )
    registration_open = models.BooleanField(
        default=True,
        help_text="Yangi studentlar qabuli ochiqmi (yopiq bo'lsa /start bosgan yangi userga 'qabul yopiq' deyiladi)"
    )
    support_enabled = models.BooleanField(
        default=False,
        help_text="Operator tizimi: talaba profili, bot orqali chat, yordamchi ustoz vazifalari "
                  "va xodimlar ish hisobi faqat shu belgilangan kurs talabalari uchun ishlaydi"
    )
    REGISTRATION_STRATEGY_CHOICES = [
        ('score_range', "Ball oralig'i bo'yicha"),
        ('capacity', "Sig'im bo'yicha ketma-ket"),
        ('role', "Rol bo'yicha (talaba/o'qituvchi)"),
    ]
    registration_strategy = models.CharField(
        max_length=20,
        choices=REGISTRATION_STRATEGY_CHOICES,
        default='score_range',
        help_text="Ro'yxatdan o'tishda studentni qaysi guruhga biriktirish mantig'i"
    )
    PAYMENT_MODE_CHOICES = [
        ('manual', "Qo'lda (admin kuzatadi)"),
        ('bot', "Bot orqali (Payme/Click)"),
    ]
    payment_mode = models.CharField(
        max_length=10,
        choices=PAYMENT_MODE_CHOICES,
        default='manual',
        help_text="Kurs to'lovi qanday boshqarilishi"
    )
    default_price = models.PositiveIntegerField(
        null=True, blank=True,
        help_text=(
            "Kurs narxi (so'm) — payment_mode='bot' bo'lsa, guruhga qo'shilgan "
            "studentga avtomatik shu summada PaymentPlan yaratiladi (admin har "
            "safar qo'lda narx belgilashi shart emas)"
        )
    )
    price_old = models.PositiveIntegerField(
        null=True, blank=True, help_text="Narx: oldingi kursda o'qiganlar uchun (so'm)")
    price_webinar = models.PositiveIntegerField(
        null=True, blank=True, help_text="Narx: vebinarga qatnashganlar uchun (so'm)")
    price_new = models.PositiveIntegerField(
        null=True, blank=True, help_text="Narx: umuman yangi talabalar uchun (so'm)")
    start_date = models.DateField(
        null=True, blank=True,
        help_text="Kurs (qabul) boshlangan sana — kunlik narx hisoblash uchun"
    )
    end_date = models.DateField(
        null=True, blank=True,
        help_text="Kurs tugash sanasi (taxminiy qo'yiladi, kurs oxiriga yaqin aniq sanaga tahrirlanadi)"
    )
    channel_telegram_id = models.CharField(
        max_length=50, blank=True, default='',
        help_text="Kursning yopiq kanali (Telegram chat id) — to'lov qilganlar shu yerga ham qo'shiladi"
    )
    channel_invite_link = models.URLField(
        max_length=255, blank=True, default='',
        help_text="Yopiq kanalga taklif havolasi"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Kurs"
        verbose_name_plural = "Kurslar"
        ordering = ['name']
    
    def __str__(self):
        return f"{self.name} ({self.code})"


class CourseStream(models.Model):
    """Kursning oqimi (sub-kurs): topic/test/reyting kursniki bilan bir xil, lekin narx, boshlanish sanasi,
    guruh va kanal alohida. Tugash sanasi bo'sh bo'lsa — kursniki."""
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='streams')
    name = models.CharField(max_length=100, help_text="Oqim nomi, masalan: Maxsus dastur 3.0 test guruhi")
    price = models.PositiveIntegerField(help_text="Oqim narxi (so'm)")
    start_date = models.DateField(help_text="Oqim boshlanish sanasi (kunlik narx va muddat shundan boshlanadi)")
    end_date = models.DateField(null=True, blank=True, help_text="Bo'sh bo'lsa — kursning tugash sanasi")
    is_active = models.BooleanField(default=True)
    registration_open = models.BooleanField(default=True, help_text="Botda 'Kurs sotib olish'da ko'rinadimi")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Kurs oqimi"
        verbose_name_plural = "Kurs oqimlari"
        ordering = ['start_date', 'id']
        unique_together = ('course', 'name')

    @property
    def effective_end_date(self):
        return self.end_date or self.course.end_date

    def __str__(self):
        return f"{self.course.name} — {self.name}"


class Group(models.Model):
    course = models.ForeignKey(
        Course,
        on_delete=models.PROTECT,
        related_name="groups",
        null=True,
        blank=True,
        help_text="Guruh qaysi kursga tegishli"
    )
    stream = models.ForeignKey(
        'CourseStream', on_delete=models.SET_NULL, null=True, blank=True, related_name='groups',
        help_text="Bo'sh — kursning asosiy guruhi; to'ldirilsa — shu oqimning guruhi"
    )
    
    name = models.CharField(max_length=100, unique=True)
    telegram_group_id = models.CharField(
        max_length=50, unique=True, null=True, blank=True, default=None)
    invite_link = models.URLField(max_length=255, null=True, blank=True, default=None)
    max_students = models.PositiveIntegerField(
        default=30,
        help_text="Guruh maksimal talabalar soni"
    )
    score_min = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Bu guruhga kiradigan minimal math_score (masalan: 1, 23, 28)"
    )
    score_max = models.PositiveSmallIntegerField(
        null=True, blank=True,
        help_text="Bu guruhga kiradigan maksimal math_score (masalan: 22, 27, 35)"
    )
    is_full = models.BooleanField(
        default=False,
        help_text="Guruh to'lganmi (avtomatik hisoblanadi)"
    )
    TARGET_ROLE_CHOICES = [
        ('student', 'Talaba'),
        ('teacher', "O'qituvchi"),
    ]
    target_role = models.CharField(
        max_length=20,
        choices=TARGET_ROLE_CHOICES,
        null=True, blank=True,
        help_text="Faqat kursning ro'yxatdan o'tish strategiyasi 'Rol bo'yicha' bo'lsa ishlatiladi"
    )
    created_at = models.DateTimeField(
        null=True, blank=True,
        help_text=(
            "Guruh yaratilgan vaqt. Shu vaqtdan OLDIN yaratilgan mavzular ushbu "
            "guruh studentlariga ko'rinmaydi (ogohlantirish, vazifa yuborish "
            "ro'yxati, haftalik hisobot) — yangi qo'shilgan guruh eski mavzular "
            "uchun mas'ul bo'lmasin deb. Bo'sh = cheklovsiz (eski guruhlar uchun)."
        )
    )

    def save(self, *args, **kwargs):
        if self._state.adding and self.created_at is None:
            from django.utils import timezone
            self.created_at = timezone.now()
        super().save(*args, **kwargs)

    def __str__(self):
        if self.course:
            return f"{self.name} ({self.course.name})"
        return self.name


class Student(models.Model):
    telegram_id = models.CharField(max_length=50, unique=True)
    full_name = models.CharField(max_length=255)
    viloyat = models.CharField(max_length=100, blank=True, default='')
    tuman = models.CharField(max_length=100, blank=True, default='')
    phone = models.CharField(max_length=20, blank=True, default='')
    phone2 = models.CharField(
        max_length=20, blank=True, default='',
        help_text="Qo'shimcha telefon raqam (operator asosiy raqam o'chiq bo'lsa shunga qo'ng'iroq qiladi)"
    )
    math_score = models.PositiveSmallIntegerField(null=True, blank=True)
    is_blocked = models.BooleanField(
        default=False,
        help_text="True bo'lsa student botda vazifa yubora olmaydi"
    )
    bot_blocked_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Talaba botni bloklagan (xabar yuborib bo'lmadi) — keyingi kiruvchi xabarda tozalanadi"
    )

    # Ko'p guruh (ko'p kurs) uchun
    groups = models.ManyToManyField(
        Group, related_name="enrolled_students", blank=True,
        help_text="Student qaysi guruhlarda o'qiydi (ko'p kurs)")

    registered_course = models.ForeignKey(
        Course, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="registered_students",
        help_text="Student ro'yxatdan o'tishda tanlagan kurs (guruhga qayta biriktirishda ishlatiladi)"
    )
    ROLE_CHOICES = [
        ('student', 'Talaba'),
        ('teacher', "O'qituvchi"),
    ]
    role = models.CharField(
        max_length=20, choices=ROLE_CHOICES, null=True, blank=True,
        help_text="Faqat 'Rol bo'yicha' strategiyali kursda ro'yxatdan o'tganda so'raladi"
    )

    def __str__(self):
        group_names = [g.name for g in self.groups.all()[:2]]
        if group_names:
            groups_str = ", ".join(group_names)
            if self.groups.count() > 2:
                groups_str += f" +{self.groups.count() - 2}"
            return f"{self.full_name} ({groups_str})"
        return self.full_name
    
    def get_all_groups(self):
        """Barcha guruhlarni qaytarish"""
        return list(self.groups.all())
    
    def get_all_courses(self):
        courses = set()
        for grp in self.groups.all():
            if grp.course:
                courses.add(grp.course.code)
        return list(courses)


class Topic(models.Model):
   
    course = models.ForeignKey(
        Course,
        on_delete=models.PROTECT,
        related_name="topics",
        null=True,
        blank=True,
        help_text="Mavzu qaysi kursga tegishli"
    )
    
    title = models.CharField(max_length=255, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=False, null=True, blank=True)
    deadline = models.DateTimeField(
        null=True, 
        blank=True,
        help_text="Deadline dan keyin topshirilsa 80% ball beriladi"
    )
    
    # Test uchun to'g'ri javoblar (JSON format: {"test_code": "+", "answers": "abc"})
    correct_answers = models.JSONField(null=True, blank=True, default=dict)
    
    # Test natijalarini batafsil ko'rsatish (har bir savol to'g'ri/noto'g'ri)
    show_detailed_results = models.BooleanField(
        default=False,
        help_text="True bo'lsa - har bir savol to'g'ri/noto'g'ri ko'rinadi. False bo'lsa - faqat umumiy natija"
    )
    activated_at = models.DateTimeField(
        null=True, blank=True,
        help_text="is_active=True bo'lgan vaqt (streak hisoblash uchun)"
    )
    rating_month_override = models.DateField(
        null=True, blank=True,
        help_text=(
            "Faqat oylik tanga reytingi/hisobotidagi UMUMIY BALLni qaysi oyga "
            "qo'shib hisoblash kerakligini belgilaydi (masalan, sentabrda faollashgan "
            "testni avgust hisobotiga qo'shish). Faqat shu maydonning yil/oyi "
            "o'qiladi (kunlik qism e'tiborga olinmaydi). Streak (ketma-ketlik) "
            "hisobiga TA'SIR QILMAYDI — u har doim haqiqiy activated_at bo'yicha "
            "hisoblanadi."
        )
    )

    sinov_kodi = models.CharField(
        max_length=50, null=True, blank=True, unique=True,
        verbose_name="Sinov kodi (umumiy)",
        help_text=(
            "Agar bu test matematikapro.uz saytidagi bir test bilan bir xil bo'lsa, "
            "ikkalasiga ham BIR XIL kod kiriting — shunda talaba qaysi birini birinchi "
            "yechsa, FAQAT o'shanga ball beriladi (ikkinchisida ball berilmaydi)."
        ),
    )

    def save(self, *args, **kwargs):
        if self.is_active and self.activated_at is None:
            from django.utils import timezone
            self.activated_at = timezone.now()
        super().save(*args, **kwargs)

    def __str__(self):
        if self.course:
            return f"{self.title} ({self.course.name})"
        return self.title


class Task(models.Model):
    TASK_TYPE_CHOICES = [
        ('test', 'Test'),
        ('assignment', 'Mock test'),
    ]
    
    
    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="tasks")
    topic = models.ForeignKey(
        Topic, on_delete=models.CASCADE, related_name="tasks")
    task_type = models.CharField(
        max_length=20, choices=TASK_TYPE_CHOICES, default='test')
    
    # Mock test uchun - fayl (eski, bitta fayl uchun, backward compat)
    file_link = models.TextField(null=True, blank=True)

    # Mock test uchun - bir nechta fayl: [{"file_id": ..., "type": "photo"/"document"}, ...]
    files = models.JSONField(null=True, blank=True, default=list)

    # Test uchun - test kodi va javoblar
    test_code = models.CharField(max_length=50, null=True, blank=True)
    test_answers = models.CharField(max_length=255, null=True, blank=True)
    
    # Baho: 0-55 gacha (test to'g'ri javoblar soni yoki mock test bahosi)
    grade = models.PositiveSmallIntegerField(
        null=True, 
        blank=True,
        help_text="Test uchun: to'g'ri javoblar soni (0-55). Vazifa uchun: admin bahosi (0-55)"
    )
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("student", "topic", "task_type")

    def __str__(self):
        return f"{self.student.full_name} → {self.topic.title} ({self.get_task_type_display()}) ({self.grade or 'Baholanmagan'})"


class AttendanceSession(models.Model):
    """Admin har dars uchun ochgan davomat sessiyasi"""
    code = models.CharField(max_length=20)
    created_by = models.CharField(max_length=50, help_text="Admin telegram_id")
    created_at = models.DateTimeField(auto_now_add=True)
    expires_at = models.DateTimeField(help_text="Sessiya tugash vaqti")
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = "Davomat sessiyasi"
        verbose_name_plural = "Davomat sessiyalari"
        ordering = ["-created_at"]

    def __str__(self):
        return f"Sessiya {self.code} ({self.created_at.strftime('%d.%m.%Y %H:%M')})"


class Attendance(models.Model):
    """Talabaning davomat yozuvi"""
    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="attendances"
    )
    session = models.ForeignKey(
        AttendanceSession, on_delete=models.CASCADE, related_name="attendances"
    )
    marked_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("student", "session")
        verbose_name = "Davomat"
        verbose_name_plural = "Davomatlar"
        ordering = ["-marked_at"]

    def __str__(self):
        return f"{self.student.full_name} — {self.session.code} ({self.marked_at.strftime('%d.%m.%Y %H:%M')})"


class InviteCode(models.Model):
    code = models.CharField(max_length=50, unique=True, default=uuid.uuid4)
    created_by = models.CharField(max_length=50)  # Admin telegram_id
    is_used = models.BooleanField(default=False)
    used_by = models.CharField(max_length=50, null=True, blank=True)  # Student telegram_id
    created_at = models.DateTimeField(auto_now_add=True)
    used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.code} - {'Ishlatilgan' if self.is_used else 'Yangi'}"


class FollowUp(models.Model):
    """Admin qo'ng'iroq qilgan talabalar ro'yxati"""
    student = models.OneToOneField(Student, on_delete=models.CASCADE, related_name='followup')
    called_at = models.DateTimeField(null=True, blank=True)
    called_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='followup_calls', help_text="Oxirgi qo'ng'iroq qilgan operator"
    )
    locked_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='followup_locks', help_text="Hozir ishlayotgan operator"
    )
    locked_until = models.DateTimeField(null=True, blank=True, help_text="Blok tugash vaqti")
    note = models.TextField(blank=True, default='')
    topic_ids_at_call = models.JSONField(null=True, blank=True, default=None,
        help_text="Qo'ng'iroq vaqtidagi topshirilmagan mavzular ID ro'yxati")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Ogohlantirish"
        verbose_name_plural = "Ogohlantirishlar"
        ordering = ['-called_at']

    def is_locked(self):
        from django.utils import timezone
        return self.locked_by_id and self.locked_until and self.locked_until > timezone.now()

    def __str__(self):
        status = f"qo'ng'iroq qilindi ({self.called_at.strftime('%d.%m.%Y')})" if self.called_at else "qo'ng'iroq qilinmagan"
        return f"{self.student.full_name} — {status}"


class CallHistory(models.Model):
    """Har bir qo'ng'iroq urinishi tarixi"""
    RESULT_CHOICES = [
        ('answered', 'Javob berdi'),
        ('not_answered', 'Ko\'tarmadi'),
        ('callback', 'Keyinroq qo\'ng\'iroq qiladi'),
        ('other', 'Boshqa'),
    ]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='call_history')
    operator = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, related_name='call_history'
    )
    called_at = models.DateTimeField(auto_now_add=True)
    note = models.TextField(blank=True, default='')
    result = models.CharField(max_length=20, choices=RESULT_CHOICES, default='answered')
    REASON_CHOICES = [
        ('no_time', "Vaqti yo'q / band"),
        ('not_understood', 'Mavzuni tushunmadi'),
        ('too_hard', "Qiyin / vazifa ko'p"),
        ('technical', 'Texnik muammo (bot, havola)'),
        ('not_interested', "Qiziqmayapti / to'xtatgan"),
        ('payment', "To'lov muammosi"),
        ('sick_away', 'Kasal / safarda'),
        ('other', 'Boshqa'),
    ]
    reason = models.CharField(
        max_length=20, choices=REASON_CHOICES, blank=True, default='',
        help_text="Talaba nega vazifani bajarmagan (AI tahlil uchun)")

    class Meta:
        verbose_name = "Qo'ng'iroq tarixi"
        verbose_name_plural = "Qo'ng'iroq tarixi"
        ordering = ['-called_at']

    def __str__(self):
        op = self.operator.get_full_name() or self.operator.username if self.operator else '?'
        return f"{self.student.full_name} ← {op} ({self.called_at.strftime('%d.%m.%Y %H:%M')})"


class CoinWallet(models.Model):
    """Student uchun kurs bo'yicha tanga hamyoni"""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="coin_wallets")
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name="coin_wallets")
    total_coins = models.PositiveIntegerField(default=0)
    current_streak = models.PositiveIntegerField(default=0)
    longest_streak = models.PositiveIntegerField(default=0)
    last_topic = models.ForeignKey(
        Topic, on_delete=models.SET_NULL, null=True, blank=True, related_name="+"
    )
    last_submitted_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Foydalanuvchi oxirgi topshirgan vaqt (streak batch aniqlash uchun)"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ("student", "course")
        verbose_name = "Tanga hamyoni"
        verbose_name_plural = "Tanga hamyonlari"
        ordering = ["-total_coins"]

    def __str__(self):
        return f"{self.student.full_name} — {self.course.name}: {self.total_coins} tanga"


class CoinTransaction(models.Model):
    """Har bir tanga berilganda log"""
    wallet = models.ForeignKey(CoinWallet, on_delete=models.CASCADE, related_name="transactions")
    topic = models.ForeignKey(Topic, on_delete=models.CASCADE, related_name="coin_transactions")
    task_type = models.CharField(max_length=20, default='test')
    result_coins = models.PositiveIntegerField(default=0)
    streak_coins = models.PositiveIntegerField(default=0)
    total_coins = models.PositiveIntegerField(default=0)
    streak_after = models.PositiveIntegerField(default=0)
    deadline_penalty = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("wallet", "topic", "task_type")
        verbose_name = "Tanga tranzaksiyasi"
        verbose_name_plural = "Tanga tranzaksiyalari"
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.wallet.student.full_name} +{self.total_coins} tanga ({self.topic.title})"


class CustomPriceTier(models.Model):
    """Superadmin o'zi qo'sha oladigan narx turi (masalan: Tekin = 0, Chegirma = 600 000).
    Barcha support kurslarda narx toifasi sifatida tanlanadi (CourseMembership.price_tier = 'c<id>').
    price=0 — tekin: to'lov rejasi 0 so'm, kirish muddati cheklanmaydi."""
    name = models.CharField(max_length=60, unique=True)
    price = models.PositiveIntegerField(default=0, help_text="So'm (0 — tekin)")
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Narx turi"
        verbose_name_plural = "Narx turlari"
        ordering = ['price', 'name']

    def __str__(self):
        return f"{self.name} — {self.price:,} so'm"


class PaymentPlan(models.Model):
    """Har bir student uchun kurs bo'yicha jami to'lashi kerak summa"""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='payment_plans')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='payment_plans')
    stream = models.ForeignKey(
        'CourseStream', on_delete=models.SET_NULL, null=True, blank=True, related_name='payment_plans',
        help_text="Oqim bo'yicha reja bo'lsa — narx/sanalar oqimdan olinadi"
    )
    total_amount = models.PositiveIntegerField(help_text="Jami to'lashi kerak summa (so'm)")
    note = models.TextField(blank=True, default='', help_text="Izoh (chegirma, maxsus narx va h.k.)")
    created_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, related_name='created_plans'
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    access_until = models.DateField(
        null=True, blank=True,
        help_text="To'langan muddat qachon tugashi (kunlik narx asosida avtomatik hisoblanadi)"
    )
    extended_until = models.DateField(
        null=True, blank=True,
        help_text="Admin bergan qo'shimcha muddat (grace period) — shu sanagacha to'lovsiz ham ruxsat"
    )

    class Meta:
        unique_together = ('student', 'course')
        verbose_name = "To'lov rejasi"
        verbose_name_plural = "To'lov rejalari"
        ordering = ['-created_at']

    def paid_total(self):
        return sum(p.amount for p in self.payments.all())

    def remaining(self):
        return max(0, self.total_amount - self.paid_total())

    def is_complete(self):
        return self.paid_total() >= self.total_amount

    def status(self):
        paid = self.paid_total()
        if self.total_amount == 0:
            return 'complete'  # tekin reja
        if paid == 0:
            return 'unpaid'
        if paid >= self.total_amount:
            return 'complete'
        return 'partial'

    def daily_rate(self):
        """Kunlik narx = jami summa / (course.end_date - course.start_date) kun.
        course sanalari to'liq kiritilmagan bo'lsa hisoblab bo'lmaydi (None)."""
        start, end = self.start_date(), self.end_date()
        if not start or not end:
            return None
        total_days = (end - start).days
        if total_days <= 0:
            return None
        return self.total_amount / total_days

    def start_date(self):
        return self.stream.start_date if self.stream_id else self.course.start_date

    def end_date(self):
        return self.stream.effective_end_date if self.stream_id else self.course.end_date

    def days_for_amount(self, amount):
        rate = self.daily_rate()
        if not rate:
            return 0
        return int(amount // rate)

    def effective_deadline(self):
        """access_until va extended_until'dan kechrog'i — shu sanagacha a'zolik amal qiladi."""
        dates = [d for d in (self.access_until, self.extended_until) if d]
        return max(dates) if dates else None

    def extend_access(self, amount):
        """Yangi to'lov kelganda chaqiriladi — access_until'ni kunlik narxga ko'ra uzaytiradi.
        Diqqat: kunlik narx joriy course.end_date bo'yicha hisoblanadi — sana keyinroq
        aniqlashtirilsa, faqat undan keyingi to'lovlar yangi nisbat bilan hisoblanadi
        (avval berilgan muddat orqaga qaytarilmaydi)."""
        from django.utils import timezone
        days = self.days_for_amount(amount)
        if days <= 0:
            if amount > 0:
                import logging
                logging.getLogger(__name__).warning(
                    "extend_access: muddat hisoblanmadi (reja %s, kurs %s: start/end sanasi yo'q yoki kunlik narx 0) — "
                    "`manage.py fix_missing_deadlines --apply` bilan tuzating", self.pk, self.course_id)
            return
        today = timezone.now().date()
        # Kurs hali boshlanmagan bo'lsa, muddat boshlanish sanasidan hisoblanadi
        # (oldindan to'lagan kunlari kurs boshlanguncha "yonib ketmasin")
        start = self.start_date()
        if start and start > today:
            today = start
        base = self.access_until if (self.access_until and self.access_until > today) else today
        self.access_until = base + timedelta(days=days)
        self.save(update_fields=['access_until', 'updated_at'])

    def __str__(self):
        return f"{self.student.full_name} — {self.course.name}: {self.total_amount:,} so'm"


class Payment(models.Model):
    """Har bir to'lov yozuvi"""
    METHOD_CHOICES = [
        ('manual', "Qo'lda"),
        ('payme', "Payme"),
        ('click', "Click"),
        ('card', "Plastik (karta o'tkazmasi)"),
    ]
    plan = models.ForeignKey(PaymentPlan, on_delete=models.CASCADE, related_name='payments')
    amount = models.PositiveIntegerField(help_text="To'langan summa (so'm)")
    paid_at = models.DateField(help_text="To'lov sanasi")
    note = models.TextField(blank=True, default='')
    method = models.CharField(
        max_length=10, choices=METHOD_CHOICES, default='manual',
        help_text="To'lov qaysi kanal orqali kirgani"
    )
    intent = models.ForeignKey(
        'PaymentIntent', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='payments', help_text="Bot orqali to'langan bo'lsa — tegishli to'lov niyati"
    )
    entered_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, related_name='entered_payments'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "To'lov"
        verbose_name_plural = "To'lovlar"
        ordering = ['-paid_at', '-created_at']

    def __str__(self):
        return f"{self.plan.student.full_name}: {self.amount:,} so'm ({self.paid_at})"


class PaymentIntent(models.Model):
    """Bot orqali (Payme/Click) to'lov uchun bitta martalik 'niyat'. Kurs to'lovi
    bo'lib-bo'lib va erkin summada bo'lishi mumkinligi sababli, PaymentPlan.total_amount
    bilan emas — student checkout tugmasini bosgan paytda kiritgan aniq summa bilan
    (shu yozuvda saqlangan) solishtiriladi."""
    PROVIDER_CHOICES = [('payme', 'Payme'), ('click', 'Click')]
    STATUS_CHOICES = [
        ('pending', 'Kutilmoqda'),
        ('paid', "To'landi"),
        ('cancelled', 'Bekor qilindi'),
    ]
    plan = models.ForeignKey(PaymentPlan, on_delete=models.CASCADE, related_name='intents')
    amount = models.PositiveIntegerField(help_text="Student kiritgan summa (so'm)")
    provider = models.CharField(
        max_length=10, choices=PROVIDER_CHOICES, blank=True, default='',
        help_text="Faqat ma'lumot uchun — bitta intentga Payme va Click checkout havolalari "
                   "ikkalasi ham beriladi (book_shop.Order kabi), qaysi biri ishlatilgani "
                   "tegishli CoursePaymeTransaction/CourseClickTransaction mavjudligidan bilinadi"
    )
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "To'lov niyati"
        verbose_name_plural = "To'lov niyatlari"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.plan.student.full_name} — {self.amount:,} so'm ({self.get_status_display()})"


class CoursePaymeTransaction(models.Model):
    """Payme Merchant API orqali kurs to'lovi uchun kelgan tranzaksiya
    (book_shop.PaymeTransaction bilan bir xil shakl — bitta Payme merchant/webhook
    ikkala mahsulotga ham xizmat qiladi, ac.intent_id orqali ajratiladi)."""
    STATE_CREATED = 1
    STATE_PERFORMED = 2
    STATE_CANCELLED = -1
    STATE_CANCELLED_AFTER_PERFORM = -2
    STATE_CHOICES = [
        (STATE_CREATED, "Yaratildi"),
        (STATE_PERFORMED, "Bajarildi"),
        (STATE_CANCELLED, "Bekor qilindi"),
        (STATE_CANCELLED_AFTER_PERFORM, "To'lovdan keyin bekor qilindi"),
    ]
    intent = models.ForeignKey(PaymentIntent, on_delete=models.CASCADE, related_name='payme_transactions')
    payme_id = models.CharField(max_length=50, unique=True, help_text="Payme transaction id")
    amount = models.PositiveIntegerField(help_text="Tiyinda (so'm * 100)")
    state = models.IntegerField(choices=STATE_CHOICES, default=STATE_CREATED)
    reason = models.IntegerField(null=True, blank=True, help_text="Bekor qilish sababi (Payme kodi)")
    create_time = models.BigIntegerField(help_text="Payme timestamp (ms)")
    perform_time = models.BigIntegerField(null=True, blank=True)
    cancel_time = models.BigIntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Kurs to'lovi — Payme tranzaksiyasi"
        verbose_name_plural = "Kurs to'lovi — Payme tranzaksiyalari"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.payme_id} — {self.get_state_display()}"


class CourseClickTransaction(models.Model):
    """Click Merchant API (Prepare/Complete) orqali kurs to'lovi uchun kelgan tranzaksiya
    (book_shop.ClickMerchantTransaction bilan bir xil shakl — bitta Click service_id
    ikkala mahsulotga ham xizmat qiladi, merchant_trans_id 'c' prefiksi orqali ajratiladi)."""
    STATE_CREATED = 1
    STATE_CONFIRMED = 2
    STATE_CANCELLED = -1
    STATE_CANCELLED_AFTER_CONFIRM = -2
    STATE_CHOICES = [
        (STATE_CREATED, "Yaratildi (Prepare)"),
        (STATE_CONFIRMED, "Tasdiqlandi (Complete)"),
        (STATE_CANCELLED, "Bekor qilindi"),
        (STATE_CANCELLED_AFTER_CONFIRM, "Tasdiqlashdan keyin bekor qilindi"),
    ]
    intent = models.ForeignKey(PaymentIntent, on_delete=models.CASCADE, related_name='click_transactions')
    click_trans_id = models.CharField(max_length=50, unique=True)
    click_paydoc_id = models.CharField(max_length=50, blank=True, default='')
    amount = models.DecimalField(max_digits=12, decimal_places=2, help_text="So'mda")
    state = models.IntegerField(choices=STATE_CHOICES, default=STATE_CREATED)
    error = models.IntegerField(null=True, blank=True, help_text="Click qaytargan xato kodi (agar bo'lsa)")
    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Kurs to'lovi — Click tranzaksiyasi"
        verbose_name_plural = "Kurs to'lovi — Click tranzaksiyalari"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.click_trans_id} — {self.get_state_display()}"


class CourseMembership(models.Model):
    """Student kurs guruhiga/kanaliga qo'shilgan/chiqarilganini kuzatadi — call-center
    (kim qaysi biriga hali kirmagan) va avtomatik to'lov-nazorati (kick/qayta qo'shish) uchun."""
    STATUS_CHOICES = [
        ('active', 'Faol'),
        ('removed_unpaid', "To'lamagani uchun chiqarilgan"),
        ('removed_blocked', 'Admin tomonidan bloklangan'),
    ]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='course_memberships')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='memberships')
    group_joined_at = models.DateTimeField(null=True, blank=True)
    group_left_at = models.DateTimeField(null=True, blank=True)
    channel_joined_at = models.DateTimeField(null=True, blank=True)
    channel_left_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='active')
    warned_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Muddat tugashiga 3 kun qolgani haqida oxirgi marta ogohlantirilgan vaqt"
    )
    PRICE_TIER_CHOICES = [
        ('old', "Oldingi kursda o'qigan"),
        ('webinar', "Vebinarga qatnashgan"),
        ('new', "Yangi talaba"),
    ]
    price_tier = models.CharField(
        max_length=10, choices=PRICE_TIER_CHOICES, blank=True, default='',
        help_text="Narx toifasi — admin/operator belgilaydi (bo'sh = hali belgilanmagan)"
    )
    warned_1d_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Muddat tugashiga 1 kun qolgani haqida oxirgi marta ogohlantirilgan vaqt"
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('student', 'course')
        verbose_name = "Kurs a'zoligi"
        verbose_name_plural = "Kurs a'zoliklari"

    def __str__(self):
        return f"{self.student.full_name} — {self.course.name} ({self.get_status_display()})"


class ExternalCourseMembershipCache(models.Model):
    """StudentCourseMembershipView (tashqi pullik test botining a'zolik tekshiruvi)
    uchun getChatMember natijasini keshlaydi. Jonli tekshiruv so'rovni bloklamasligi
    uchun fon oqimida (background thread) ishlaydi va natijani shu yerga yozadi;
    keyingi so'rovlar buni DB tekshiruvi bilan birga hisobga oladi. CourseMembership
    modelidan ataylab alohida — u to'lov-nazorati/call-center oqimiga tegishli,
    bu esa faqat tashqi API javobini tezlashtirish uchun."""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='+')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='+')
    is_live_member = models.BooleanField()
    checked_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('student', 'course')


class OperatorProfile(models.Model):
    """Operator uchun qo'shimcha profil — biriktirilgan guruhlar"""
    user = models.OneToOneField(
        'auth.User', on_delete=models.CASCADE, related_name='operator_profile'
    )
    assigned_groups = models.ManyToManyField(
        Group, blank=True, related_name='operators',
        verbose_name='Biriktirilgan guruhlar'
    )

    class Meta:
        verbose_name = "Operator profili"
        verbose_name_plural = "Operator profillari"

    def __str__(self):
        return f"{self.user.username} — operator profili"


class StaffTelegram(models.Model):
    """Xodim (superadmin/operator) Django User'ini Telegram akkauntiga bog'laydi —
    vazifa bot ichidagi "📊 Panel" WebApp orqali avtomatik login uchun."""
    user = models.OneToOneField(
        'auth.User', on_delete=models.CASCADE, related_name='staff_telegram'
    )
    telegram_id = models.BigIntegerField(unique=True)
    menu_button_set = models.BooleanField(
        default=False,
        help_text="Bot chatida Panel tugmasi o'rnatilganmi (xodim /start bosmagan bo'lsa False)"
    )
    linked_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+'
    )
    linked_at = models.DateTimeField(auto_now_add=True)
    last_login_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Xodim Telegram bog'lanishi"
        verbose_name_plural = "Xodim Telegram bog'lanishlari"

    def __str__(self):
        return f"{self.user.username} ↔ {self.telegram_id}"


class TeacherProfile(models.Model):
    """Yordamchi ustoz — operator talabaning savolini unga vazifa (HelpTask) qilib yo'naltiradi."""
    user = models.OneToOneField(
        'auth.User', on_delete=models.CASCADE, related_name='teacher_profile'
    )
    operators = models.ManyToManyField(
        'auth.User', blank=True, related_name='assistant_teachers',
        verbose_name="Biriktirilgan operatorlar"
    )

    class Meta:
        verbose_name = "Yordamchi ustoz"
        verbose_name_plural = "Yordamchi ustozlar"

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} — ustoz"


class HelpTask(models.Model):
    """Operator → yordamchi ustoz: talabaning savoli/tushunmagan mavzusi bo'yicha vazifa."""
    STATUS_CHOICES = [
        ('new', 'Yangi'),
        ('in_progress', 'Jarayonda'),
        ('closed', 'Yopilgan'),
    ]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='help_tasks')
    created_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, related_name='created_help_tasks'
    )
    assigned_to = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, related_name='assigned_help_tasks'
    )
    note = models.TextField(help_text="Operator izohi: talaba nimani tushunmagan")
    status = models.CharField(max_length=15, choices=STATUS_CHOICES, default='new')
    resolution = models.TextField(blank=True, default='', help_text="Ustozning yopishdagi xulosasi")
    created_at = models.DateTimeField(auto_now_add=True)
    taken_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)
    reminded_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Ustoz vazifasi"
        verbose_name_plural = "Ustoz vazifalari"
        ordering = ['-created_at']
        indexes = [models.Index(fields=['assigned_to', 'status'])]

    def __str__(self):
        return f"#{self.id} {self.student.full_name} → {self.assigned_to} ({self.get_status_display()})"


class SupportMessage(models.Model):
    """Talaba ↔ xodim yozishmasi (bot orqali). Suhbat talabaga bog'lanadi, Telegram
    reply-zanjiriga emas — oraliqda bot boshqa xabar yuborsa ham tarix uzilmaydi."""
    DIRECTION_CHOICES = [('in', 'Talabadan'), ('out', 'Xodimdan')]
    CONTENT_CHOICES = [
        ('text', 'Matn'), ('photo', 'Rasm'), ('document', 'Fayl'), ('voice', 'Ovozli'),
        ('audio', 'Audio'), ('video', 'Video'), ('video_note', 'Video xabar'),
        ('sticker', 'Stiker'), ('animation', 'GIF'), ('contact', 'Kontakt'),
        ('location', 'Joylashuv'), ('other', 'Boshqa'),
    ]
    DELIVERY_CHOICES = [('ok', 'Yetkazildi'), ('failed', 'Xato'), ('blocked', 'Bot bloklangan')]

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='support_messages')
    direction = models.CharField(max_length=3, choices=DIRECTION_CHOICES)
    sender = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='sent_support_messages',
        help_text="Chiquvchi xabarni yozgan xodim"
    )
    content_type = models.CharField(max_length=15, choices=CONTENT_CHOICES, default='text')
    text = models.TextField(blank=True, default='', help_text="Matn yoki fayl izohi (caption)")
    file_id = models.CharField(max_length=255, blank=True, default='')
    file_name = models.CharField(max_length=255, blank=True, default='')
    mime_type = models.CharField(max_length=100, blank=True, default='')
    tg_message_id = models.BigIntegerField(null=True, blank=True)
    delivery = models.CharField(max_length=10, choices=DELIVERY_CHOICES, default='ok')
    error = models.CharField(max_length=255, blank=True, default='')
    task = models.ForeignKey(
        HelpTask, on_delete=models.SET_NULL, null=True, blank=True, related_name='messages'
    )
    is_read = models.BooleanField(default=False, help_text="Kiruvchi xabarni xodim ko'rganmi")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "Yozishma xabari"
        verbose_name_plural = "Yozishma xabarlari"
        ordering = ['created_at']
        indexes = [
            models.Index(fields=['student', 'created_at']),
            models.Index(fields=['direction', 'is_read']),
        ]

    def __str__(self):
        arrow = '→' if self.direction == 'in' else '←'
        return f"{self.student.full_name} {arrow} {self.get_content_type_display()}: {self.text[:40]}"


class PayRate(models.Model):
    """Xodimlar ishi uchun stavkalar — superadmin o'zgartiradi. WorkLog yozilganda summa
    nusxalanadi, shuning uchun stavka o'zgarsa o'tgan oylar hisobi o'zgarmaydi."""
    ACTION_CHOICES = [
        ('contact', "Operator: talaba bilan kunlik ish (javob berilgan qo'ng'iroq yoki chat)"),
        ('call_unanswered', "Operator: javob berilmagan qo'ng'iroq"),
        ('payment_attached', "Operator: to'lov biriktirish"),
        ('task_closed', "Ustoz: yopilgan vazifa"),
    ]
    action = models.CharField(max_length=30, choices=ACTION_CHOICES, unique=True)
    amount = models.PositiveIntegerField(default=0, help_text="So'm")
    updated_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Ish stavkasi"
        verbose_name_plural = "Ish stavkalari"

    def __str__(self):
        return f"{self.get_action_display()}: {self.amount} so'm"


class WorkLog(models.Model):
    """Xodimning har bir haqli ishi — oylik shu jadvaldan hisoblanadi."""
    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='work_logs')
    action = models.CharField(max_length=30, choices=PayRate.ACTION_CHOICES)
    student = models.ForeignKey(Student, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    amount = models.PositiveIntegerField(default=0, help_text="Yozilgan paytdagi stavka (so'm)")
    work_date = models.DateField(db_index=True)
    call = models.ForeignKey(CallHistory, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    message = models.ForeignKey(SupportMessage, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    task = models.ForeignKey(HelpTask, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    payment = models.ForeignKey('Payment', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    flagged = models.BooleanField(default=False)
    flag_reason = models.CharField(max_length=255, blank=True, default='')
    rejected = models.BooleanField(
        default=False, help_text="Superadmin rad etgan — oylik hisobiga kirmaydi"
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Ish yozuvi"
        verbose_name_plural = "Ish yozuvlari"
        ordering = ['-created_at']
        constraints = [
            # Operator bitta talaba bilan bir kunda faqat 1 ta "contact" oladi
            models.UniqueConstraint(
                fields=['user', 'student', 'work_date'],
                condition=models.Q(action='contact'),
                name='uniq_contact_per_student_day',
            ),
        ]

    def __str__(self):
        return f"{self.user} · {self.get_action_display()} · {self.amount} ({self.work_date})"


class StaffSalary(models.Model):
    """Xodimning belgilangan (qat'iy) oylik maoshi. Bo'lsa — ish hisobi (haqli ishlar) ustiga qo'shiladi."""
    user = models.OneToOneField('auth.User', on_delete=models.CASCADE, related_name='salary')
    fixed_monthly = models.PositiveIntegerField(default=0, help_text="Oyiga qat'iy maosh (so'm), 0 — yo'q")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Belgilangan oylik"
        verbose_name_plural = "Belgilangan oyliklar"

    def __str__(self):
        return f"{self.user}: {self.fixed_monthly:,}"


class StaffPayout(models.Model):
    """Xodimga ma'lum oy uchun oylik to'langani (superadmin belgilaydi). Belgilanganda Xarajatlarga
    ('Oylik' kategoriyasi, kurs bilan) avtomatik yoziladi."""
    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='payouts')
    month = models.DateField(help_text="Oyning 1-sanasi")
    course = models.ForeignKey('Course', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    amount = models.PositiveIntegerField(help_text="To'langan summa (so'm)")
    calculated = models.PositiveIntegerField(default=0, help_text="To'lash paytidagi hisoblangan summa")
    paid_at = models.DateField()
    note = models.CharField(max_length=255, blank=True, default='')
    expense = models.ForeignKey('Expense', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Oylik to'lovi"
        verbose_name_plural = "Oylik to'lovlari"
        ordering = ['-month', '-created_at']
        constraints = [models.UniqueConstraint(fields=['user', 'month', 'course'], name='uniq_payout_user_month_course')]

    def __str__(self):
        return f"{self.user} · {self.month:%Y-%m} · {self.amount:,}"


class ScheduleConfig(models.Model):
    """Bot'dagi rejalashtirilgan (cron) vazifalar uchun sozlama — admin panel orqali boshqariladi"""
    job_key = models.CharField(max_length=50)
    course = models.ForeignKey(
        'Course', on_delete=models.CASCADE, null=True, blank=True,
        related_name='schedule_configs',
        help_text="Bo'sh = umumiy/standart sozlama (o'ziga xos sozlamasi bo'lmagan kurslar uchun)"
    )
    enabled = models.BooleanField(default=True)
    weekdays = models.CharField(
        max_length=30, blank=True, default='',
        help_text="vergul bilan: mon,tue,wed,thu,fri,sat,sun. Bo'sh = har kuni"
    )
    hour = models.PositiveSmallIntegerField(default=21)
    minute = models.PositiveSmallIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Schedule sozlamasi"
        verbose_name_plural = "Schedule sozlamalari"
        constraints = [
            models.UniqueConstraint(
                fields=['job_key', 'course'], name='unique_job_key_course'
            ),
        ]

    def __str__(self):
        scope = self.course.name if self.course_id else "umumiy"
        return f"{self.job_key} [{scope}] ({'on' if self.enabled else 'off'})"


class WeeklyReportSetting(models.Model):
    """Haftalik PDF hisobot uchun qaysi mavzular ko'rsatilishi (oxirgi 10 ta yoki aniq oy)"""
    mode = models.CharField(max_length=10, default='last10')  # 'last10' | 'month'
    year = models.PositiveSmallIntegerField(null=True, blank=True)
    month = models.PositiveSmallIntegerField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Haftalik PDF sozlamasi"
        verbose_name_plural = "Haftalik PDF sozlamalari"

    def __str__(self):
        return f"{self.mode} {self.year or ''}-{self.month or ''}"


class MonthlyStreakSetting(models.Model):
    """
    Belgilangan (year, month) uchun 'oylik streak rejimi'ni yoqadi.
    Yoqilgan bo'lsa — Tangalarim/reyting/PDF'da o'sha oy bo'yicha streak
    va tanga hisob-kitobi shu oyning birinchi mavzusidan 1 deb qayta
    (on-the-fly, DB'ga yozmasdan) hisoblanadi — oldingi oylardagi uzviylik
    hisobga olinmaydi. O'chirilgan bo'lsa — global (butun davr) streak ishlatiladi.
    """
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    enabled = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Oylik streak sozlamasi"
        verbose_name_plural = "Oylik streak sozlamalari"
        unique_together = ('year', 'month')

    def __str__(self):
        return f"{self.year}-{self.month:02d} ({'on' if self.enabled else 'off'})"


class ExamCheck(models.Model):
    """Operator tomonidan so'ralgan joriy imtihon holati (student+kurs bo'yicha bitta yozuv)"""

    TOOK_CHOICES = [
        ('unknown', "So'ralmagan"),
        ('yes', "Topshirdi"),
        ('no', "Topshirmadi"),
    ]
    PASSED_CHOICES = [
        ('unknown', "Noma'lum"),
        ('yes', "O'tdi"),
        ('no', "O'tmadi"),
    ]

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='exam_checks')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='exam_checks')

    took_exam = models.CharField(max_length=10, choices=TOOK_CHOICES, default='unknown')
    passed = models.CharField(max_length=10, choices=PASSED_CHOICES, default='unknown')
    note = models.TextField(blank=True, default='')

    asked_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='exam_checks_asked'
    )
    asked_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ('student', 'course')
        verbose_name = "Imtihon holati"
        verbose_name_plural = "Imtihon holatlari"

    def __str__(self):
        return f"{self.student.full_name} — {self.get_took_exam_display()} / {self.get_passed_display()}"


class ExpenseCategory(models.Model):
    """Xarajat kategoriyasi (superadmin o'zi qo'sha oladi)"""
    name = models.CharField(max_length=50, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Xarajat kategoriyasi"
        verbose_name_plural = "Xarajat kategoriyalari"
        ordering = ['name']

    def __str__(self):
        return self.name


class Employee(models.Model):
    """Markaz xodimi (oylik xarajatlarini kim uchun kiritilayotganini belgilash uchun)"""
    full_name = models.CharField(max_length=150)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Xodim"
        verbose_name_plural = "Xodimlar"
        ordering = ['full_name']

    def __str__(self):
        return self.full_name


class Expense(models.Model):
    """Markaz xarajatlari (ijara, oylik, marketing va h.k.)"""

    category = models.ForeignKey(
        ExpenseCategory, on_delete=models.PROTECT, related_name='expenses'
    )
    employee = models.ForeignKey(
        Employee, on_delete=models.SET_NULL, null=True, blank=True, related_name='expenses',
        help_text="Oylik kabi xodimga tegishli xarajatlar uchun (ixtiyoriy)"
    )
    course = models.ForeignKey(
        'Course', on_delete=models.SET_NULL, null=True, blank=True, related_name='expenses',
        help_text="Qaysi kursga tegishli (bo'sh — umumiy xarajat)"
    )
    amount = models.PositiveIntegerField(help_text="Xarajat summasi (so'm)")
    spent_at = models.DateField(help_text="Xarajat sanasi")
    note = models.TextField(blank=True, default='')
    created_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, related_name='entered_expenses'
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Xarajat"
        verbose_name_plural = "Xarajatlar"
        ordering = ['-spent_at', '-created_at']

    def __str__(self):
        return f"{self.category.name}: {self.amount:,} so'm ({self.spent_at})"


class Lead(models.Model):
    """/start bosgan, lekin ro'yxatdan o'tishni tugatmagan (yoki hali talaba bo'lmagan) odam.
    Bot RegisterState qadamlarini kuzatib `step` ni yangilaydi — operator shu bo'yicha
    qaysi bosqichda qolib ketganini ko'radi va bog'lanadi."""
    telegram_id = models.CharField(max_length=32, unique=True)
    username = models.CharField(max_length=64, blank=True, default='')
    first_name = models.CharField(max_length=128, blank=True, default='')
    step = models.CharField(max_length=24, default='start', help_text="Oxirgi qadam (RegisterState nomi)")
    start_count = models.PositiveIntegerField(default=1)
    first_started_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(default=timezone.now)
    contacted_at = models.DateTimeField(null=True, blank=True)
    contacted_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='contacted_leads'
    )
    note = models.TextField(blank=True, default='')

    class Meta:
        verbose_name = "Lid (start bosgan)"
        verbose_name_plural = "Lidlar (start bosganlar)"
        ordering = ['-last_seen_at']

    def __str__(self):
        return f"{self.first_name or self.telegram_id} ({self.step})"


class AIChatMessage(models.Model):
    """AI matematika yordamchi yozishmasi (Mini App)."""
    ROLE_CHOICES = [('user', 'Talaba'), ('assistant', 'AI')]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='ai_messages')
    role = models.CharField(max_length=10, choices=ROLE_CHOICES)
    text = models.TextField(blank=True, default='')
    has_image = models.BooleanField(default=False)
    is_math = models.BooleanField(default=True, help_text="Klassifikator: matematik savolmi")
    counted = models.BooleanField(
        default=False, help_text="Kunlik limitga hisoblanadimi (faqat matematik savollar)")
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "AI yozishma"
        verbose_name_plural = "AI yozishmalar"
        ordering = ['id']
        indexes = [models.Index(fields=['student', 'role', 'created_at'])]


class AIJob(models.Model):
    """AI savol navbati: so'rov darhol saqlanadi, ai_worker javobni fonda hisoblaydi."""
    STATUS = [('pending', 'Navbatda'), ('processing', 'Ishlanmoqda'), ('done', 'Tayyor')]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='ai_jobs')
    user_message = models.ForeignKey(
        AIChatMessage, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    text = models.TextField(blank=True, default='')
    image_b64 = models.TextField(blank=True, default='')
    media_type = models.CharField(max_length=30, default='image/jpeg')
    unlimited = models.BooleanField(default=False)
    status = models.CharField(max_length=12, choices=STATUS, default='pending', db_index=True)
    result_status = models.CharField(max_length=10, blank=True, default='')  # ok|refused|error
    result_text = models.TextField(blank=True, default='')
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "AI navbat"
        verbose_name_plural = "AI navbat"
        indexes = [models.Index(fields=['status', 'id'])]


class BookBonus(models.Model):
    """Kurs narxining 50% va undan ko'pini to'lagan talabaga bonus kitob. Bosqichlar:
    eligible (ro'yxatda, admin yuborishi kerak) → sent (admin yubordi) →
    received / not_received (operator qo'ng'iroq qilib so'radi). Har bir bosqich
    kim va qachon belgilagani bilan saqlanadi (hisobot uchun)."""
    STAGE_CHOICES = [
        ('eligible', "Yuborilishi kerak"),
        ('sent', "Yuborildi (operator tasdig'i kutilmoqda)"),
        ('received', "Talaba oldi"),
        ('not_received', "Talaba olmadi"),
    ]
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='book_bonuses')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='book_bonuses')
    stage = models.CharField(max_length=15, choices=STAGE_CHOICES, default='eligible', db_index=True)
    eligible_at = models.DateTimeField(default=timezone.now)
    sent_at = models.DateTimeField(null=True, blank=True)
    sent_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    sent_note = models.CharField(max_length=255, blank=True, default='', help_text="Yuborish usuli/trek raqami")
    confirmed_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    confirm_note = models.CharField(max_length=255, blank=True, default='')

    class Meta:
        unique_together = ('student', 'course')
        verbose_name = "Bonus kitob"
        verbose_name_plural = "Bonus kitoblar"
        ordering = ['eligible_at']

    def __str__(self):
        return f"{self.student.full_name} — {self.course.name}: {self.get_stage_display()}"


class CourseChannel(models.Model):
    """Kursning yopiq kanallari (bitta kursda bir nechta bo'lishi mumkin). Course.channel_telegram_id —
    eski kod uchun birinchi kanalning nusxasi (channels.py sinxronlaydi)."""
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='channels')
    stream = models.ForeignKey(
        'CourseStream', on_delete=models.SET_NULL, null=True, blank=True, related_name='channels',
        help_text="Bo'sh — kursning asosiy kanali; to'ldirilsa — shu oqimning kanali"
    )
    title = models.CharField(max_length=100, blank=True, default='')
    telegram_id = models.CharField(max_length=50, unique=True)
    invite_link = models.URLField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Kurs kanali"
        verbose_name_plural = "Kurs kanallari"
        ordering = ['id']

    def __str__(self):
        return f"{self.course.name} — {self.title or self.telegram_id}"


class ChannelMembership(models.Model):
    """Talaba aynan shu kanalda bormi (CourseMembership.channel_* — barcha kanallar bo'yicha umumiy)."""
    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name='channel_memberships')
    channel = models.ForeignKey(CourseChannel, on_delete=models.CASCADE, related_name='memberships')
    joined_at = models.DateTimeField(null=True, blank=True)
    left_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ('student', 'channel')


class PaymentLog(models.Model):
    """To'lov yozuvlari ustida qilingan o'zgartirish/o'chirishlar tarixi (audit)."""
    ACTION_CHOICES = [('edit', "O'zgartirildi"), ('delete', "O'chirildi")]
    student = models.ForeignKey(Student, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    plan = models.ForeignKey(PaymentPlan, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    payment_id = models.PositiveIntegerField(null=True, blank=True)
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    old_amount = models.PositiveIntegerField(default=0)
    new_amount = models.PositiveIntegerField(null=True, blank=True)
    details = models.TextField(blank=True, default='', help_text="Eski va yangi qiymatlar")
    by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "To'lov o'zgarishi"
        verbose_name_plural = "To'lov o'zgarishlari"
        ordering = ['-created_at']


class BulkMessage(models.Model):
    """Dashboard'dan ro'yxatdagi talabalarga bot orqali ommaviy xabar (fon jarayoni yuboradi)."""
    STATUS_CHOICES = [('pending', 'Navbatda'), ('sending', 'Yuborilmoqda'), ('done', 'Tugadi')]

    created_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, related_name='+')
    title = models.CharField(max_length=255, help_text="Qaysi ro'yxatga yuborilgan")
    text = models.TextField()
    course = models.ForeignKey(Course, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                               help_text="{sana}/{qoldiq} shu kurs rejasidan olinadi")
    student_ids = models.JSONField(default=list)
    audience = models.CharField(max_length=20, blank=True, help_text="Auditoriya kaliti (natijani kuzatish uchun)")
    ref_id = models.PositiveIntegerField(null=True, blank=True, help_text="Mavzu yoki davomat sessiyasi id")
    total = models.PositiveIntegerField(default=0)
    sent = models.PositiveIntegerField(default=0)
    failed = models.PositiveIntegerField(default=0)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Ommaviy xabar"
        verbose_name_plural = "Ommaviy xabarlar"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.title}: {self.sent}/{self.total}"


class MessageTemplate(models.Model):
    """Dashboard'dagi "Xabar yuborish" uchun tayyor matnlar (admin tahrirlaydi)."""
    CATEGORY_CHOICES = [('tolov', "To'lov"), ('vazifa', 'Vazifa'), ('bayram', 'Bayram'), ('boshqa', 'Boshqa')]
    title = models.CharField(max_length=100)
    category = models.CharField(max_length=10, choices=CATEGORY_CHOICES, default='boshqa')
    text = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Xabar shabloni"
        verbose_name_plural = "Xabar shablonlari"
        ordering = ['category', 'id']

    def __str__(self):
        return self.title


class AIReport(models.Model):
    """AI Tahlil: Gemini tahlili yoki savol-javob. Snapshot — Gemini'ga yuborilgan (shaxsiy ma'lumotsiz) raqamlar."""
    KIND_CHOICES = [('analysis', 'Tahlil'), ('ask', 'Savol')]
    STATUS_CHOICES = [('running', 'Jarayonda'), ('done', 'Tayyor'), ('error', 'Xato')]
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default='analysis')
    course = models.ForeignKey(Course, on_delete=models.CASCADE, related_name='ai_reports')
    days = models.PositiveSmallIntegerField(default=14)
    question = models.TextField(blank=True, default='')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='running')
    result = models.JSONField(null=True, blank=True)
    snapshot = models.JSONField(null=True, blank=True)
    error = models.CharField(max_length=300, blank=True, default='')
    model_name = models.CharField(max_length=60, blank=True, default='')
    input_tokens = models.PositiveIntegerField(default=0)
    output_tokens = models.PositiveIntegerField(default=0)
    created_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = "AI tahlil"
        verbose_name_plural = "AI tahlillar"
        ordering = ['-id']
