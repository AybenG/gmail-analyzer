from enum import Enum


class Category(str, Enum):
    NEWSLETTER = "newsletter"
    PROMOTION_MARKETING = "promotion_marketing"
    SPAM_SUSPICIOUS = "spam_suspicious"
    TRANSACTIONAL_IMPORTANT = "transactional_important"
    PERSONAL_HUMAN = "personal_human"
    WORK_SCHOOL_IMPORTANT = "work_school_important"
    SYSTEM_AUTOMATED = "system_automated"
    UNKNOWN = "unknown"


IMPORTANCE_RANK: dict[Category, int] = {
    Category.TRANSACTIONAL_IMPORTANT: 1,
    Category.WORK_SCHOOL_IMPORTANT: 1,
    Category.PERSONAL_HUMAN: 2,
    Category.SYSTEM_AUTOMATED: 3,
    Category.NEWSLETTER: 4,
    Category.PROMOTION_MARKETING: 5,
    Category.UNKNOWN: 6,
    Category.SPAM_SUSPICIOUS: 7,
}

LOW_VALUE_CATEGORIES = {
    Category.NEWSLETTER,
    Category.PROMOTION_MARKETING,
    Category.SPAM_SUSPICIOUS,
}
