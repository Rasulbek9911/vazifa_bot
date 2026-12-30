from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


class Region(models.Model):
    """Viloyat"""
    name = models.CharField(max_length=100, unique=True)

    class Meta:
        verbose_name = "Viloyat"
        verbose_name_plural = "Viloyatlar"
        ordering = ['name']

    def __str__(self):
        return self.name


class District(models.Model):
    """Tuman (viloyatga bog'liq)"""
    region = models.ForeignKey(Region, on_delete=models.CASCADE, related_name='districts')
    name = models.CharField(max_length=100)

    class Meta:
        verbose_name = "Tuman"
        verbose_name_plural = "Tumanlar"
        ordering = ['name']
        unique_together = ('region', 'name')

    def __str__(self):
        return f"{self.name} ({self.region.name})"


class Book(models.Model):
    """Sotuvdagi kitob"""
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default='')
    price = models.PositiveIntegerField(help_text="Narxi (so'm)")
    image = models.ImageField(upload_to='book_covers/', blank=True, null=True, help_text="Muqova rasmi (botda ko'rsatiladi)")
    is_active = models.BooleanField(default=True, help_text="Botda ko'rsatilsinmi")
    is_sold_out = models.BooleanField(
        "Tugagan", default=False,
        help_text="Belgilansa — kitob ro'yxatda qoladi, lekin tanlash va to'lash yopiladi",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Kitob"
        verbose_name_plural = "Kitoblar"
        ordering = ['title']

    def __str__(self):
        return f"{self.title} — {self.price:,} so'm"

    def sold_out_message(self) -> str:
        return f"{self.title} kitobi tugagan. To'lov qilmang."


class BookSample(models.Model):
    """Kitobdan namuna PDF (bir kitobga bir nechta bo'lishi mumkin)"""
    book = models.ForeignKey(Book, on_delete=models.CASCADE, related_name='samples')
    title = models.CharField(max_length=200, blank=True, default='')
    file = models.FileField(upload_to='book_samples/')
    order = models.PositiveIntegerField(default=0, help_text="Yuborilish tartibi")

    class Meta:
        verbose_name = "Namuna PDF"
        verbose_name_plural = "Namuna PDF'lar"
        ordering = ['order', 'id']

    def __str__(self):
        return self.title or f"{self.book.title} — namuna #{self.pk}"


class Order(models.Model):
    """Kitob buyurtmasi — bot orqali bosqichma-bosqich to'ldiriladi"""

    STEP_CHOICES = [
        ('region', "Viloyat tanlanmoqda"),
        ('district', "Tuman tanlanmoqda"),
        ('first_name', "Ism kiritilmoqda"),
        ('last_name', "Familya kiritilmoqda"),
        ('phone', "Telefon kiritilmoqda"),
        ('phone2', "Zahira telefon kiritilmoqda"),
        ('book', "Kitob tanlanmoqda"),
        ('sample_sent', "Namuna yuborildi"),
        ('confirm', "Tasdiqlash kutilmoqda"),
        ('payment', "To'lov kutilmoqda"),
        ('done', "Yakunlangan"),
    ]

    STATUS_CHOICES = [
        ('draft', "Jarayonda"),
        ('confirmed', "Tasdiqlangan"),
        ('payment_pending', "To'lov kutilmoqda"),
        ('paid', "To'langan"),
        ('operator_verified', "Operator tasdiqladi"),
        ('delivered', "Yetkazib berildi"),
        ('operator_failed', "Bog'lanib bo'lmadi"),
        ('cancelled', "Bekor qilingan"),
    ]

    SHIPPING_METHOD_CHOICES = [
        ('bts', "BTS"),
        ('post', "Oddiy pochta"),
    ]

    telegram_id = models.CharField(max_length=50)

    shipping_method = models.CharField(
        max_length=10, choices=SHIPPING_METHOD_CHOICES, blank=True, default='',
        help_text="Operator mijoz bilan kelishgan yuborish usuli"
    )

    region = models.ForeignKey(Region, on_delete=models.SET_NULL, null=True, blank=True, related_name='orders')
    district = models.ForeignKey(District, on_delete=models.SET_NULL, null=True, blank=True, related_name='orders')
    first_name = models.CharField(max_length=100, blank=True, default='')
    last_name = models.CharField(max_length=100, blank=True, default='')
    phone = models.CharField(max_length=20, blank=True, default='')
    phone2 = models.CharField(max_length=20, blank=True, default='', help_text="Zahira telefon raqam")
    book = models.ForeignKey(Book, on_delete=models.SET_NULL, null=True, blank=True, related_name='orders')
    quantity = models.PositiveIntegerField(default=1, validators=[MinValueValidator(1)], help_text="Nechta dona")

    step = models.CharField(max_length=20, choices=STEP_CHOICES, default='region')
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')

    verified_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='verified_orders'
    )
    verified_at = models.DateTimeField(null=True, blank=True)
    verify_note = models.TextField(blank=True, default='')

    converted_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='converted_orders',
        help_text="Mijoz to'lovni yakunlamay turgan bo'lsa, qo'ng'iroq qilib ko'ndirgan operator",
    )
    converted_at = models.DateTimeField(null=True, blank=True)

    call_locked_by = models.ForeignKey(
        'auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='locked_orders',
        help_text="'Ko'ndirildi' deb belgilagan operator — shu mijozga boshqa operatorlar qo'ng'iroq yoza olmaydi",
    )
    call_locked_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Buyurtma"
        verbose_name_plural = "Buyurtmalar"
        ordering = ['-created_at']

    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def total_price(self):
        return (self.book.price * self.quantity) if self.book else 0
    total_price.short_description = "Jami summa"

    def attribute_conversion(self):
        """To'lov 'paid' bo'lganda chaqiriladi — agar shu buyurtmaga oxirgi marta
        qo'ng'iroq qilgan operator bo'lsa, ko'ndirgan operator sifatida belgilaydi."""
        if self.converted_by_id:
            return
        last_call = self.calls.order_by('-called_at').first()
        if last_call is None:
            return
        self.converted_by = last_call.operator
        self.converted_at = timezone.now()
        self.save(update_fields=['converted_by', 'converted_at'])

    def __str__(self):
        return f"{self.full_name() or self.telegram_id} — {self.get_status_display()}"


class OrderChangeLog(models.Model):
    """Tasdiqlashdan oldin foydalanuvchi tomonidan o'zgartirilgan maydonlar tarixi"""
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='changes')
    field_name = models.CharField(max_length=50)
    old_value = models.CharField(max_length=255, blank=True, default='')
    new_value = models.CharField(max_length=255, blank=True, default='')
    changed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "O'zgartirish tarixi"
        verbose_name_plural = "O'zgartirishlar tarixi"
        ordering = ['-changed_at']

    def __str__(self):
        return f"{self.order_id}: {self.field_name} ({self.old_value} → {self.new_value})"


class OrderCallLog(models.Model):
    """Operator to'lov qilmagan mijozga qo'ng'iroq qilgani va natijasi haqida yozuv"""

    OUTCOME_CHOICES = [
        ('convinced', "Ko'ndirildi (to'lashga rozi bo'ldi)"),
        ('no_answer', "Bog'lanib bo'lmadi"),
        ('refused', "Rad etdi"),
        ('call_again', "Qayta qo'ng'iroq qilinadi"),
    ]

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='calls')
    operator = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='order_calls')
    outcome = models.CharField(max_length=20, choices=OUTCOME_CHOICES)
    note = models.TextField(blank=True, default='')
    called_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Qo'ng'iroq yozuvi"
        verbose_name_plural = "Qo'ng'iroq yozuvlari"
        ordering = ['-called_at']

    def __str__(self):
        return f"{self.order_id}: {self.operator} — {self.get_outcome_display()}"


class PaymeTransaction(models.Model):
    """Payme Merchant API orqali kelgan tranzaksiya"""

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

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='payme_transactions')
    payme_id = models.CharField(max_length=50, unique=True, help_text="Payme transaction id")
    amount = models.PositiveIntegerField(help_text="Tiyinda (so'm * 100)")
    state = models.IntegerField(choices=STATE_CHOICES, default=STATE_CREATED)
    reason = models.IntegerField(null=True, blank=True, help_text="Bekor qilish sababi (Payme kodi)")

    create_time = models.BigIntegerField(help_text="Payme timestamp (ms)")
    perform_time = models.BigIntegerField(null=True, blank=True)
    cancel_time = models.BigIntegerField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Payme tranzaksiyasi"
        verbose_name_plural = "Payme tranzaksiyalari"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.payme_id} — {self.get_state_display()}"


class ClickTelegramPayment(models.Model):
    """Telegram Bot Payments API orqali Click provayderi bilan amalga oshirilgan to'lov"""
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='click_telegram_payments')
    telegram_charge_id = models.CharField(max_length=255, unique=True)
    provider_charge_id = models.CharField(max_length=255, blank=True, default='')
    amount = models.PositiveIntegerField(help_text="Tiyinda (so'm * 100)")
    currency = models.CharField(max_length=10, default='UZS')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Click (Telegram) to'lovi"
        verbose_name_plural = "Click (Telegram) to'lovlari"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.telegram_charge_id} — buyurtma #{self.order_id}"


class ClickMerchantTransaction(models.Model):
    """Click Merchant API (Prepare/Complete) orqali kelgan tranzaksiya"""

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

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='click_merchant_transactions')
    click_trans_id = models.CharField(max_length=50, unique=True)
    click_paydoc_id = models.CharField(max_length=50, blank=True, default='')
    amount = models.DecimalField(max_digits=12, decimal_places=2, help_text="So'mda")
    state = models.IntegerField(choices=STATE_CHOICES, default=STATE_CREATED)
    error = models.IntegerField(null=True, blank=True, help_text="Click qaytargan xato kodi (agar bo'lsa)")

    created_at = models.DateTimeField(auto_now_add=True)
    confirmed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Click Merchant tranzaksiyasi"
        verbose_name_plural = "Click Merchant tranzaksiyalari"
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.click_trans_id} — {self.get_state_display()}"


class PaymeMerchantKey(models.Model):
    """
    Payme ChangePassword metodi orqali dinamik almashtiriladigan merchant kaliti.
    Bitta qator (singleton, id=1) — .env dagi PAYME_KEY faqat boshlang'ich qiymat,
    kalit shu yerda yangilanadi (Payme kabineti kalitni istalgan vaqt almashtirishi mumkin).
    """
    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    key = models.CharField(max_length=255)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Payme merchant kaliti"
        verbose_name_plural = "Payme merchant kaliti"

    def __str__(self):
        return "Payme merchant key"


class CheckoutNotice(models.Model):
    """
    To'lov ekranida (narx pastida) ko'rsatiladigan qo'shimcha xabar — masalan,
    yetkazib berish endi bepulligi haqida. Admin panel orqali tahrirlanadi,
    kod o'zgartirmasdan matnni yangilash uchun. Bitta qator (singleton, id=1).
    """
    id = models.PositiveSmallIntegerField(primary_key=True, default=1)
    message = models.TextField(
        blank=True, default='',
        help_text="Buyurtma to'lov ekranida narx pastida ko'rsatiladi. Bo'sh qoldirsangiz — hech narsa ko'rsatilmaydi.",
    )
    is_active = models.BooleanField(default=True, help_text="O'chirilsa — xabar ko'rsatilmaydi (matn saqlanib qoladi)")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "To'lov ekrani xabari"
        verbose_name_plural = "To'lov ekrani xabari"

    def __str__(self):
        return "To'lov ekrani xabari"

    @classmethod
    def get_active_message(cls) -> str:
        obj = cls.objects.filter(id=1).first()
        if obj and obj.is_active and obj.message.strip():
            return obj.message.strip()
        return ''
