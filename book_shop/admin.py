from django.contrib import admin
from django.utils.html import format_html

from .models import (
    Region, District, Book, BookSample, Order, OrderChangeLog, OrderCallLog,
    PaymeTransaction, ClickTelegramPayment, ClickMerchantTransaction, CheckoutNotice,
)


class DistrictInline(admin.TabularInline):
    model = District
    extra = 1


@admin.register(Region)
class RegionAdmin(admin.ModelAdmin):
    list_display = ('name',)
    search_fields = ('name',)
    inlines = [DistrictInline]


class BookSampleInline(admin.TabularInline):
    model = BookSample
    extra = 1


@admin.register(Book)
class BookAdmin(admin.ModelAdmin):
    list_display = ('title', 'price', 'image_preview', 'is_active', 'is_sold_out', 'created_at')
    list_editable = ('is_sold_out',)
    list_filter = ('is_active', 'is_sold_out')
    search_fields = ('title',)
    inlines = [BookSampleInline]

    def image_preview(self, obj):
        if obj.image:
            return format_html('<img src="{}" style="height:40px;border-radius:4px">', obj.image.url)
        return "—"
    image_preview.short_description = "Rasm"


class OrderChangeLogInline(admin.TabularInline):
    model = OrderChangeLog
    extra = 0
    readonly_fields = ('field_name', 'old_value', 'new_value', 'changed_at')
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


class OrderCallLogInline(admin.TabularInline):
    model = OrderCallLog
    extra = 0
    readonly_fields = ('operator', 'outcome', 'note', 'called_at')
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        'full_name', 'phone', 'book', 'quantity', 'total_price',
        'region', 'district', 'status', 'shipping_method', 'converted_by', 'created_at',
    )
    list_filter = ('status', 'step', 'shipping_method', 'book', 'region')
    search_fields = ('=id', 'first_name', 'last_name', 'phone', 'phone2', 'telegram_id')
    inlines = [OrderCallLogInline, OrderChangeLogInline]
    readonly_fields = ('created_at', 'updated_at')
    fieldsets = (
        ("Mijoz ma'lumotlari", {
            'fields': ('telegram_id', 'first_name', 'last_name', 'phone', 'phone2', 'region', 'district'),
        }),
        ("Buyurtma", {
            'fields': ('book', 'quantity', 'shipping_method'),
        }),
        ("Holat (bosqichlar: draft → confirmed → payment_pending → paid → operator_verified → delivered)", {
            'fields': ('step', 'status', 'verified_by', 'verified_at', 'verify_note'),
        }),
        ("Ko'ndirish (operator qo'ng'iroq qilib to'lovga ko'ndirgan bo'lsa)", {
            'fields': ('converted_by', 'converted_at'),
        }),
        ("Qo'ng'iroq bloki ('Ko'ndirildi' deb belgilangach, boshqa operatorlar chaqira olmaydi)", {
            'fields': ('call_locked_by', 'call_locked_at'),
        }),
        ("Vaqt", {
            'fields': ('created_at', 'updated_at'),
        }),
    )


@admin.register(OrderCallLog)
class OrderCallLogAdmin(admin.ModelAdmin):
    list_display = ('order', 'operator', 'outcome', 'called_at')
    list_filter = ('outcome', 'operator')
    search_fields = ('order__first_name', 'order__last_name', 'order__phone')


@admin.register(PaymeTransaction)
class PaymeTransactionAdmin(admin.ModelAdmin):
    list_display = ('payme_id', 'order', 'amount', 'state', 'created_at')
    list_filter = ('state',)
    search_fields = ('payme_id',)


@admin.register(ClickTelegramPayment)
class ClickTelegramPaymentAdmin(admin.ModelAdmin):
    list_display = ('telegram_charge_id', 'order', 'amount', 'currency', 'created_at')
    search_fields = ('telegram_charge_id', 'provider_charge_id')


@admin.register(ClickMerchantTransaction)
class ClickMerchantTransactionAdmin(admin.ModelAdmin):
    list_display = ('click_trans_id', 'order', 'amount', 'state', 'created_at')
    list_filter = ('state',)
    search_fields = ('click_trans_id', 'click_paydoc_id')


@admin.register(CheckoutNotice)
class CheckoutNoticeAdmin(admin.ModelAdmin):
    """Bitta qatorli (singleton) sozlama — qo'shish faqat hali qator yo'q bo'lsa ruxsat etiladi."""
    list_display = ('is_active', 'updated_at')

    def has_add_permission(self, request):
        return not CheckoutNotice.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        obj, _ = CheckoutNotice.objects.get_or_create(id=1, defaults={
            'message': (
                "🚚 Yetkazib berish uchun alohida to'lov qilmaysiz — dastavka xarajatini biz o'zimiz to'laymiz."
            ),
        })
        from django.shortcuts import redirect
        from django.urls import reverse
        return redirect(reverse('admin:book_shop_checkoutnotice_change', args=[obj.pk]))
