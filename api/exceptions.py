"""Consistent JSON exception formatting for mobile clients."""
from rest_framework.views import exception_handler
from rest_framework.response import Response
from rest_framework import status


def custom_exception_handler(exc, context):
    response = exception_handler(exc, context)
    if response is None:
        return None
    if isinstance(response.data, dict):
        if 'detail' not in response.data:
            first_msg = ''
            for k, v in response.data.items():
                if isinstance(v, list) and v:
                    first_msg = f'{k}: {v[0]}' if k != 'non_field_errors' else str(v[0])
                    break
                elif isinstance(v, str):
                    first_msg = f'{k}: {v}'
                    break
            response.data = {
                'detail': first_msg or 'Request validation failed.',
                'errors': response.data,
            }
    elif isinstance(response.data, list):
        response.data = {
            'detail': str(response.data[0]) if response.data else 'Request failed.',
            'errors': response.data,
        }
    return response
