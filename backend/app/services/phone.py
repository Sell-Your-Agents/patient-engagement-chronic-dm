"""Phone numbers: one rule for Indian mobile numbers, used everywhere a number is saved.

An Indian mobile number is 10 digits starting with 6, 7, 8 or 9. It is always saved with the country
code, as +91XXXXXXXXXX. People write it in many ways, all accepted:
  9849012345, 98490 12345, +91 98490 12345, 919849012345, +91-98490-12345, 09849012345
"""
import re
from typing import Optional

COUNTRY_CODE = "+91"
# 10 digits, the first 6, 7, 8 or 9
_MOBILE_RE = re.compile(r"[6-9]\d{9}")

INVALID_MOBILE = "Enter a 10-digit Indian mobile number starting with 6, 7, 8 or 9 (e.g. 9876543210 or +919876543210)"


def indian_mobile(raw: Optional[str]) -> Optional[str]:
    """The number as +91XXXXXXXXXX if it is an Indian mobile number, written any common way; else None."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]  # +91 / 91 in front
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]  # 0 in front (trunk prefix)
    return f"{COUNTRY_CODE}{digits}" if _MOBILE_RE.fullmatch(digits) else None


def clean_caller_number(raw: Optional[str]) -> str:
    """A number from the phone network or the browser test page, as it should be saved.

    An Indian mobile number becomes +91XXXXXXXXXX. Anything else (a landline, a foreign number) is kept as
    "+" and its digits, so the call is still logged; "" when there are no digits at all.
    """
    mobile = indian_mobile(raw)
    if mobile:
        return mobile
    digits = re.sub(r"\D", "", raw or "")
    return f"+{digits}" if digits else ""
