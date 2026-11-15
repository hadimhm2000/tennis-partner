"""خطاهای دامنه — همه پیام‌ها فارسی و مناسب نمایش به کاربر."""


class DomainError(Exception):
    """خطای قواعد کسب‌وکار؛ status_code برای تبدیل به کد HTTP است."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
