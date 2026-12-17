"""Modular real SMS OTP provider integrations (MSG91, Twilio, Fast2SMS, Webhook)."""
import base64
from dataclasses import dataclass
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from django.conf import settings
from django.utils.module_loading import import_string


@dataclass
class SMSDeliveryResult:
    ok: bool
    provider_name: str
    reference_id: str = ''
    delivery_status: str = ''
    error_message: str = ''
    raw_status_code: int = 0


class BaseSMSProvider:
    """Abstract SMS OTP gateway adapter so providers can be swapped without touching CRM views."""

    provider_name = 'base'

    def send_otp(
        self,
        *,
        mobile_e164: str,
        otp: str,
        haji_name: str,
        company_name: str,
        expiry_minutes: int,
        sender_id: str = '',
        template_id: str = '',
    ) -> SMSDeliveryResult:
        raise NotImplementedError('SMS provider must implement send_otp().')


class UnconfiguredSMSProvider(BaseSMSProvider):
    """Fail-safe default refusing to fabricate SMS sends when no real provider is configured."""

    provider_name = 'unconfigured'

    def send_otp(self, **kwargs) -> SMSDeliveryResult:
        return SMSDeliveryResult(
            ok=False,
            provider_name=self.provider_name,
            delivery_status='FAILED',
            error_message=(
                'Real SMS gateway is not configured. Configure SMS_PROVIDER (msg91, twilio, fast2sms, or webhook) '
                'and provider API credentials in server environment settings.'
            ),
        )


class MSG91SMSProvider(BaseSMSProvider):
    """MSG91 v5 OTP / Flow SMS Gateway."""

    provider_name = 'msg91'

    def send_otp(
        self,
        *,
        mobile_e164: str,
        otp: str,
        haji_name: str,
        company_name: str,
        expiry_minutes: int,
        sender_id: str = '',
        template_id: str = '',
    ) -> SMSDeliveryResult:
        api_key = os.environ.get('SMS_API_KEY', getattr(settings, 'SMS_API_KEY', '')).strip()
        tpl_id = (template_id or os.environ.get('SMS_TEMPLATE_ID', getattr(settings, 'SMS_TEMPLATE_ID', ''))).strip()
        sender = (sender_id or os.environ.get('SMS_SENDER_ID', getattr(settings, 'SMS_SENDER_ID', ''))).strip()
        if not api_key or not tpl_id:
            return SMSDeliveryResult(
                ok=False,
                provider_name=self.provider_name,
                delivery_status='FAILED',
                error_message='MSG91 credentials (SMS_API_KEY and SMS_TEMPLATE_ID) are required.',
            )

        digits_mobile = ''.join(ch for ch in mobile_e164 if ch.isdigit())
        payload = {
            'template_id': tpl_id,
            'recipients': [
                {
                    'mobiles': digits_mobile,
                    'var1': haji_name[:40],
                    'var2': otp,
                    'var3': str(expiry_minutes),
                }
            ],
        }
        if sender:
            payload['sender'] = sender

        req = urllib.request.Request(
            'https://control.msg91.com/api/v5/flow/',
            data=json.dumps(payload).encode('utf-8'),
            headers={
                'authkey': api_key,
                'Content-Type': 'application/json',
                'Accept': 'application/json',
            },
            method='POST',
        )
        return _execute_json_request(req, provider_name=self.provider_name)


class TwilioSMSProvider(BaseSMSProvider):
    """Twilio Programmable SMS REST API integration."""

    provider_name = 'twilio'

    def send_otp(
        self,
        *,
        mobile_e164: str,
        otp: str,
        haji_name: str,
        company_name: str,
        expiry_minutes: int,
        sender_id: str = '',
        template_id: str = '',
    ) -> SMSDeliveryResult:
        account_sid = os.environ.get('SMS_TWILIO_ACCOUNT_SID', getattr(settings, 'SMS_TWILIO_ACCOUNT_SID', '')).strip()
        auth_token = os.environ.get('SMS_TWILIO_AUTH_TOKEN', getattr(settings, 'SMS_TWILIO_AUTH_TOKEN', '')).strip()
        from_number = (sender_id or os.environ.get('SMS_FROM_NUMBER', getattr(settings, 'SMS_FROM_NUMBER', ''))).strip()
        if not account_sid or not auth_token or not from_number:
            return SMSDeliveryResult(
                ok=False,
                provider_name=self.provider_name,
                delivery_status='FAILED',
                error_message='Twilio credentials (SMS_TWILIO_ACCOUNT_SID, SMS_TWILIO_AUTH_TOKEN, SMS_FROM_NUMBER) are required.',
            )

        body_text = (
            f'{company_name}: Your Welcome Kit handover verification OTP is {otp}. '
            f'Valid for {expiry_minutes} minutes. Do not share this code.'
        )
        form_bytes = urllib.parse.urlencode({
            'To': mobile_e164,
            'From': from_number,
            'Body': body_text,
        }).encode('utf-8')
        basic_auth = base64.b64encode(f'{account_sid}:{auth_token}'.encode('utf-8')).decode('ascii')
        req = urllib.request.Request(
            f'https://api.twilio.com/2010-04-01/Accounts/{account_sid}/Messages.json',
            data=form_bytes,
            headers={
                'Authorization': f'Basic {basic_auth}',
                'Content-Type': 'application/x-www-form-urlencoded',
                'Accept': 'application/json',
            },
            method='POST',
        )
        timeout = int(getattr(settings, 'SMS_TIMEOUT_SECONDS', 15) or 15)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw_code = getattr(resp, 'status', 200)
                data = json.loads(resp.read().decode('utf-8') or '{}')
                sid = str(data.get('sid') or '')
                status = str(data.get('status') or 'sent').upper()
                if 200 <= raw_code < 300 and sid:
                    return SMSDeliveryResult(
                        ok=True,
                        provider_name=self.provider_name,
                        reference_id=sid,
                        delivery_status=status,
                        raw_status_code=raw_code,
                    )
                return SMSDeliveryResult(
                    ok=False,
                    provider_name=self.provider_name,
                    delivery_status='FAILED',
                    error_message=str(data.get('message') or 'Twilio rejected SMS request.'),
                    raw_status_code=raw_code,
                )
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode('utf-8', errors='replace')[:250]
            return SMSDeliveryResult(
                ok=False,
                provider_name=self.provider_name,
                delivery_status='FAILED',
                error_message=f'Twilio HTTP {exc.code}: {err_body}',
                raw_status_code=exc.code,
            )
        except Exception as exc:
            return SMSDeliveryResult(
                ok=False,
                provider_name=self.provider_name,
                delivery_status='FAILED',
                error_message=f'Twilio delivery error: {exc}',
            )


class Fast2SMSProvider(BaseSMSProvider):
    """Fast2SMS BulkV2 OTP / DLT Gateway."""

    provider_name = 'fast2sms'

    def send_otp(
        self,
        *,
        mobile_e164: str,
        otp: str,
        haji_name: str,
        company_name: str,
        expiry_minutes: int,
        sender_id: str = '',
        template_id: str = '',
    ) -> SMSDeliveryResult:
        api_key = os.environ.get('SMS_API_KEY', getattr(settings, 'SMS_API_KEY', '')).strip()
        if not api_key:
            return SMSDeliveryResult(
                ok=False,
                provider_name=self.provider_name,
                delivery_status='FAILED',
                error_message='Fast2SMS API key (SMS_API_KEY) is required.',
            )

        digits = ''.join(ch for ch in mobile_e164 if ch.isdigit())
        # Fast2SMS expects 10-digit Indian mobile number for OTP route
        number_10 = digits[-10:] if len(digits) >= 10 else digits
        route = os.environ.get('SMS_FAST2SMS_ROUTE', getattr(settings, 'SMS_FAST2SMS_ROUTE', 'otp')).strip() or 'otp'
        payload = {
            'route': route,
            'numbers': number_10,
            'variables_values': otp,
        }
        sender = (sender_id or os.environ.get('SMS_SENDER_ID', getattr(settings, 'SMS_SENDER_ID', ''))).strip()
        tpl_id = (template_id or os.environ.get('SMS_TEMPLATE_ID', getattr(settings, 'SMS_TEMPLATE_ID', ''))).strip()
        if route == 'dlt' and sender and tpl_id:
            payload.update({'sender_id': sender, 'message': tpl_id, 'variables_values': f'{otp}|{expiry_minutes}'})

        req = urllib.request.Request(
            'https://www.fast2sms.com/dev/bulkV2',
            data=json.dumps(payload).encode('utf-8'),
            headers={
                'authorization': api_key,
                'Content-Type': 'application/json',
                'Accept': 'application/json',
            },
            method='POST',
        )
        return _execute_json_request(req, provider_name=self.provider_name)


class WebhookSMSProvider(BaseSMSProvider):
    """Generic authenticated JSON webhook adapter for custom enterprise SMS gateways."""

    provider_name = 'webhook'

    def send_otp(
        self,
        *,
        mobile_e164: str,
        otp: str,
        haji_name: str,
        company_name: str,
        expiry_minutes: int,
        sender_id: str = '',
        template_id: str = '',
    ) -> SMSDeliveryResult:
        endpoint = os.environ.get('SMS_CUSTOM_ENDPOINT', getattr(settings, 'SMS_CUSTOM_ENDPOINT', '')).strip()
        api_key = os.environ.get('SMS_API_KEY', getattr(settings, 'SMS_API_KEY', '')).strip()
        if not endpoint:
            return SMSDeliveryResult(
                ok=False,
                provider_name=self.provider_name,
                delivery_status='FAILED',
                error_message='SMS_CUSTOM_ENDPOINT is required for webhook SMS provider.',
            )

        payload = {
            'to': mobile_e164,
            'otp': otp,
            'message': f'{company_name}: Welcome Kit verification OTP is {otp}. Valid for {expiry_minutes} minutes.',
            'sender_id': sender_id or os.environ.get('SMS_SENDER_ID', ''),
            'template_id': template_id or os.environ.get('SMS_TEMPLATE_ID', ''),
            'expiry_minutes': expiry_minutes,
        }
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if api_key:
            headers['Authorization'] = f'Bearer {api_key}'
        req = urllib.request.Request(endpoint, data=json.dumps(payload).encode('utf-8'), headers=headers, method='POST')
        return _execute_json_request(req, provider_name=self.provider_name)


def _execute_json_request(req: urllib.request.Request, *, provider_name: str) -> SMSDeliveryResult:
    timeout = int(getattr(settings, 'SMS_TIMEOUT_SECONDS', 15) or 15)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw_code = getattr(resp, 'status', 200)
            body = json.loads(resp.read().decode('utf-8') or '{}')
            # Fast2SMS uses {"return": true/false}, MSG91 uses {"type": "success"/"error"}
            if body.get('return') is False or str(body.get('type', '')).lower() == 'error':
                return SMSDeliveryResult(
                    ok=False,
                    provider_name=provider_name,
                    delivery_status='FAILED',
                    error_message=str(body.get('message') or 'SMS provider rejected request.'),
                    raw_status_code=raw_code,
                )
            ref = str(
                body.get('request_id')
                or body.get('message_id')
                or body.get('sid')
                or body.get('id')
                or 'ACCEPTED'
            )
            return SMSDeliveryResult(
                ok=200 <= raw_code < 300,
                provider_name=provider_name,
                reference_id=ref[:120],
                delivery_status='SENT',
                raw_status_code=raw_code,
            )
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode('utf-8', errors='replace')[:250]
        return SMSDeliveryResult(
            ok=False,
            provider_name=provider_name,
            delivery_status='FAILED',
            error_message=f'SMS provider HTTP {exc.code}: {err_body}',
            raw_status_code=exc.code,
        )
    except Exception as exc:
        return SMSDeliveryResult(
            ok=False,
            provider_name=provider_name,
            delivery_status='FAILED',
            error_message=f'SMS delivery error: {exc}',
        )


BUILTIN_SMS_PROVIDERS = {
    'unconfigured': UnconfiguredSMSProvider,
    'msg91': MSG91SMSProvider,
    'twilio': TwilioSMSProvider,
    'fast2sms': Fast2SMSProvider,
    'webhook': WebhookSMSProvider,
}


def get_sms_provider(provider_name: str | None = None) -> BaseSMSProvider:
    raw = (
        provider_name
        or os.environ.get('SMS_PROVIDER', getattr(settings, 'SMS_PROVIDER', 'unconfigured'))
        or 'unconfigured'
    ).strip()
    lower = raw.lower()
    if lower in BUILTIN_SMS_PROVIDERS:
        return BUILTIN_SMS_PROVIDERS[lower]()
    if '.' in raw:
        cls = import_string(raw)
        return cls()
    return UnconfiguredSMSProvider()
