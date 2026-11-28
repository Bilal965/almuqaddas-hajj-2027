from django.contrib import admin
from payments.models import PaymentReceipt, PaymentTransaction


@admin.register(PaymentTransaction)
class PaymentTransactionAdmin(admin.ModelAdmin):
    list_display = ('sr_no', 'haji', 'payment_mode', 'transaction_date', 'reference_no', 'amount', 'status')
    list_filter = ('payment_mode', 'status', 'transaction_date')
    search_fields = ('sr_no', 'haji__full_name', 'haji__surname', 'reference_no')


@admin.register(PaymentReceipt)
class PaymentReceiptAdmin(admin.ModelAdmin):
    list_display = ('receipt_number', 'transaction', 'original_filename', 'uploaded_at')
