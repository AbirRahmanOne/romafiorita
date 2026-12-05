import datetime
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)

from app.models import ProductTier, StaffRole

Locale = str  # "it" | "en"


# --- Auth ----------------------------------------------------------------


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class StaffMe(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    role: StaffRole


# --- Catalog (public, localised) -----------------------------------------


class VariantRead(BaseModel):
    id: str  # public sku
    tier: ProductTier
    price_cents: int
    description_it: str | None = None
    description_en: str | None = None
    images: list[str] = []
    active: bool
    is_default: bool
    same_day: bool
    exact_time: bool


class ProductRead(BaseModel):
    slug: str
    name: str
    subtitle: str | None = None
    occasion: str | None = None
    category: str | None = None
    flower_type: str | None = None
    tags: list[str] = []
    images: list[str] = []
    variants: list[VariantRead]


class ProductListResponse(BaseModel):
    items: list[ProductRead]


class OccasionRead(BaseModel):
    slug: str
    name_it: str
    name_en: str


class OccasionListResponse(BaseModel):
    items: list[OccasionRead]


class AddonRead(BaseModel):
    id: str  # public code
    name_it: str
    name_en: str
    price_cents: int


class AddonListResponse(BaseModel):
    items: list[AddonRead]


# --- Catalog writes (admin) ----------------------------------------------


class VariantCreate(BaseModel):
    tier: ProductTier
    price_cents: int = Field(ge=0)
    description_it: str | None = None
    description_en: str | None = None
    images: list[str] = []
    is_default: bool = False
    is_active: bool = True
    same_day: bool = True
    exact_time: bool = True
    stock: int | None = Field(default=None, ge=0)


class ProductCreate(BaseModel):
    slug: str = Field(min_length=1, max_length=160)
    name_it: str = Field(min_length=1)
    name_en: str = Field(min_length=1)
    subtitle_it: str | None = None
    subtitle_en: str | None = None
    occasion: str | None = None
    category: str | None = None
    flower_type: str | None = None
    tags: list[str] = []
    images: list[str] = []
    is_active: bool = True
    variants: list[VariantCreate] = Field(min_length=1)


class AdminVariantRead(BaseModel):
    id: str  # sku
    tier: ProductTier
    price_cents: int
    description_it: str | None
    description_en: str | None
    images: list[str]
    is_active: bool
    is_default: bool
    same_day: bool
    exact_time: bool
    stock: int | None


class AdminProductRead(BaseModel):
    slug: str
    name_it: str
    name_en: str
    subtitle_it: str | None
    subtitle_en: str | None
    occasion: str | None
    category: str | None
    flower_type: str | None
    tags: list[str]
    images: list[str]
    is_active: bool
    variants: list[AdminVariantRead]


class AdminProductListResponse(BaseModel):
    items: list[AdminProductRead]


class ProductPatch(BaseModel):
    """Partial update. ``variants`` upserts by tier (others are left untouched)."""

    name_it: str | None = Field(default=None, min_length=1)
    name_en: str | None = Field(default=None, min_length=1)
    subtitle_it: str | None = None
    subtitle_en: str | None = None
    occasion: str | None = None
    category: str | None = None
    flower_type: str | None = None
    tags: list[str] | None = None
    images: list[str] | None = None
    is_active: bool | None = None
    variants: list[VariantCreate] | None = None


# --- Delivery ------------------------------------------------------------


DeliveryTypeIn = Literal["standard", "midnight"]
ShiftIn = Literal["MORNING", "EVENING"]
_HHMM = r"^([01]\d|2[0-3]):[0-5]\d$"
_SLUG = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
Postcode = Annotated[str, StringConstraints(pattern=r"^\d{5}$")]


class DeliveryAreaRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slug: str
    name_it: str
    name_en: str
    postcodes: list[str]


class DeliveryAreaListResponse(BaseModel):
    items: list[DeliveryAreaRead]


class AdminDeliveryAreaRead(DeliveryAreaRead):
    id: int
    active: bool
    sort_order: int


class AdminDeliveryAreaList(BaseModel):
    items: list[AdminDeliveryAreaRead]


class DeliveryAreaCreate(BaseModel):
    slug: str = Field(pattern=_SLUG, max_length=64)
    name_it: str = Field(min_length=1, max_length=128)
    name_en: str = Field(min_length=1, max_length=128)
    active: bool = True
    sort_order: int = 0
    postcodes: list[Postcode] = []


class DeliveryAreaUpdate(BaseModel):
    slug: str | None = Field(default=None, pattern=_SLUG, max_length=64)
    name_it: str | None = Field(default=None, min_length=1, max_length=128)
    name_en: str | None = Field(default=None, min_length=1, max_length=128)
    active: bool | None = None
    sort_order: int | None = None
    postcodes: list[Postcode] | None = None


class ShiftAvailability(BaseModel):
    code: ShiftIn
    start: str  # HH:MM Europe/Rome
    end: str
    fee_cents: int
    available: bool
    full: bool  # capacity reached (vs. closed by cut-off / blocked date)
    order_by: datetime.datetime  # cut-off for this shift, Rome offset


class MidnightAvailability(BaseModel):
    fee_cents: int
    at: datetime.datetime  # 00:00 at the start of the chosen date, Rome offset
    night_of: datetime.date  # the evening before: "night between night_of and date"
    available: bool
    full: bool
    order_by: datetime.datetime


class DeliveryAvailability(BaseModel):
    date: datetime.date
    blocked: bool
    shifts: list[ShiftAvailability]
    midnight: MidnightAvailability


# --- Cart / quote --------------------------------------------------------


class CartItem(BaseModel):
    variant_id: str
    quantity: int = Field(ge=1, le=99)
    addons: list[str] = []


class CartQuoteRequest(BaseModel):
    items: list[CartItem] = Field(min_length=1)
    delivery_type: DeliveryTypeIn = "standard"
    delivery_shift: ShiftIn | None = None  # standard: prices the chosen shift


class CartQuoteResponse(BaseModel):
    subtotal_cents: int
    delivery_cents: int
    time_fee_cents: int
    total_cents: int
    currency: str = "EUR"


# --- Checkout ------------------------------------------------------------


class SenderIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=32)
    country: str | None = Field(default=None, min_length=2, max_length=2)
    locale: str = Field(default="it", pattern="^(it|en)$")


class RecipientIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    phone: str | None = Field(default=None, max_length=32)
    address_line: str = Field(min_length=1, max_length=512)
    cap: str = Field(pattern=r"^\d{5}$")
    city: str = Field(min_length=1, max_length=128)
    address_type: str = Field(default="HOME", max_length=32)
    notes: str | None = Field(default=None, max_length=500)  # buzzer, floor, apt


class CheckoutRequest(BaseModel):
    items: list[CartItem] = Field(min_length=1)
    area: str = Field(min_length=1, max_length=64)  # delivery area slug
    delivery_type: DeliveryTypeIn = "standard"
    delivery_date: datetime.date  # Rome date (midnight = 00:00 at its start)
    delivery_shift: ShiftIn | None = None  # required for standard
    sender: SenderIn
    recipient: RecipientIn
    card_message: str | None = Field(default=None, max_length=300)
    hide_sender: bool = False


class CheckoutResponse(BaseModel):
    order_number: str
    token: str
    client_secret: str
    subtotal_cents: int
    delivery_cents: int
    time_fee_cents: int
    total_cents: int
    currency: str = "EUR"


# --- Tracking (public-safe) ----------------------------------------------


class TimelineStep(BaseModel):
    status: str
    done: bool


class TrackItem(BaseModel):
    name: str
    tier: str


class TrackResponse(BaseModel):
    order_number: str
    status: str
    timeline: list[TimelineStep]
    bouquet_photo: str | None
    delivery_slot: str | None
    total_cents: int
    items: list[TrackItem]


# --- Admin orders --------------------------------------------------------


class OrderAddon(BaseModel):
    code: str
    name: str
    price_cents: int


class AdminOrderItem(BaseModel):
    name: str
    tier: str | None
    quantity: int
    unit_price_cents: int
    slug: str | None = None
    image: str | None = None  # ordered tier's photo, else the product's first
    addons: list[OrderAddon] = []


class OrderEventRead(BaseModel):
    actor: str
    from_status: str | None
    to_status: str | None
    note: str | None


class AdminOrderRead(BaseModel):
    id: int
    number: str
    status: str
    sender_name: str | None
    sender_email: str | None
    sender_country: str | None
    recipient_name: str | None
    recipient_address: str | None
    recipient_cap: str | None
    recipient_city: str | None = None
    recipient_phone: str | None = None
    recipient_notes: str | None = None
    recipient_address_type: str | None = None
    delivery_type: str  # STANDARD | EXACT_MIDNIGHT
    delivery_shift: str | None  # MORNING | EVENING | MIDNIGHT
    delivery_area: str | None
    delivery_date: datetime.date | None
    slot_start: datetime.datetime | None
    slot_end: datetime.datetime | None
    total_cents: int
    currency: str
    card_message: str | None
    hide_sender: bool
    bouquet_photo: str | None
    items: list[AdminOrderItem]
    events: list[OrderEventRead] = []


class AdminOrderListResponse(BaseModel):
    items: list[AdminOrderRead]
    counts: dict[str, int]


class PhotoBody(BaseModel):
    url: str = Field(min_length=1, max_length=512)


class RefundBody(BaseModel):
    amount_cents: int | None = Field(default=None, ge=1)
    reason: str | None = Field(default=None, max_length=255)


# --- Payment requests (custom orders) ------------------------------------


class CustomItem(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    price_cents: int = Field(ge=0)


class PaymentRequestCreate(BaseModel):
    customer: str = Field(min_length=1, max_length=255)
    email: EmailStr
    whatsapp: str | None = Field(default=None, max_length=32)
    recipient: str | None = Field(default=None, max_length=512)
    delivery_slot: str | None = Field(default=None, max_length=128)
    card_message: str | None = Field(default=None, max_length=300)
    items: list[CustomItem] = Field(min_length=1)
    expiry_hours: int = Field(default=48, ge=1, le=720)
    discount_cents: int = Field(default=0, ge=0)
    hide_sender: bool = False
    locale: str = Field(default="it", pattern="^(it|en)$")


class PaymentRequestUpdate(BaseModel):
    customer: str | None = Field(default=None, min_length=1, max_length=255)
    email: EmailStr | None = None
    whatsapp: str | None = Field(default=None, max_length=32)
    recipient: str | None = Field(default=None, max_length=512)
    delivery_slot: str | None = Field(default=None, max_length=128)
    card_message: str | None = Field(default=None, max_length=300)
    items: list[CustomItem] | None = Field(default=None, min_length=1)
    discount_cents: int | None = Field(default=None, ge=0)
    hide_sender: bool | None = None


class PaymentRequestRead(BaseModel):
    id: int
    order_number: str
    customer: str
    email: str
    whatsapp: str | None
    amount_cents: int
    currency: str
    status: str
    # Raw token: present only on create/resend/duplicate/edit; None in lists.
    token: str | None = None
    expires_at: datetime.datetime
    last_viewed_at: datetime.datetime | None
    items: list[CustomItem]
    recipient: str | None
    delivery_slot: str | None
    card_message: str | None
    discount_cents: int
    hide_sender: bool


class PaymentRequestListResponse(BaseModel):
    items: list[PaymentRequestRead]


# --- Public pay / verify -------------------------------------------------


class LocalEstimate(BaseModel):
    currency: str
    amount_cents: int


class PaySummary(BaseModel):
    order_number: str
    items: list[CustomItem]
    recipient: str | None
    delivery_slot: str | None
    card_message: str | None
    amount_cents: int
    currency: str
    local_estimate: LocalEstimate | None = None
    status: str
    expires_at: datetime.datetime


class PayIntentResponse(BaseModel):
    client_secret: str
    order_number: str


class VerifyRequest(BaseModel):
    order_number: str = Field(min_length=1, max_length=20)
    email: EmailStr


class VerifyResponse(BaseModel):
    genuine: bool
    order_number: str | None = None
    amount_cents: int | None = None
    status: str | None = None


# --- Settings ------------------------------------------------------------


class BusinessIdentity(BaseModel):
    # Nullable until the client supplies real values (spec §J).
    company_name: str | None = None
    address: str | None = None
    vat_number: str | None = None
    pec: str | None = None
    phone: str | None = None
    whatsapp: str | None = None
    email: str | None = None


class Cutoffs(BaseModel):
    rome_hour: int = Field(ge=0, le=23)  # same-day cut-off (placeholder 14)


class ShiftSetting(BaseModel):
    start: str = Field(pattern=_HHMM)
    end: str = Field(pattern=_HHMM)
    fee_cents: int = Field(ge=0)  # 0 allowed
    capacity: int = Field(ge=0, le=500)  # deliveries per shift per day

    @model_validator(mode="after")
    def _check_span(self) -> "ShiftSetting":
        if self.start >= self.end:  # HH:MM sorts lexically
            raise ValueError("start must be earlier than end")
        return self


class Shifts(BaseModel):
    MORNING: ShiftSetting
    EVENING: ShiftSetting


class MidnightSetting(BaseModel):
    fee_cents: int = Field(ge=0)
    capacity: int = Field(ge=0, le=500)  # max deliveries per night


class DeliverySettings(BaseModel):
    shifts: Shifts
    midnight: MidnightSetting


_DATE = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}-\d{2}$")]


class SettingsRead(BaseModel):
    cutoffs: Cutoffs
    blocked_dates: list[str]
    delivery: DeliverySettings
    notification_recipients: list[str]
    business: BusinessIdentity


class PublicSettings(BaseModel):
    cutoffs: Cutoffs
    blocked_dates: list[str]
    delivery: DeliverySettings


class SettingsUpdate(BaseModel):
    cutoffs: Cutoffs | None = None
    blocked_dates: list[_DATE] | None = None
    delivery: DeliverySettings | None = None
    notification_recipients: list[str] | None = None
    business: BusinessIdentity | None = None


# --- Staff ---------------------------------------------------------------


class StaffRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    role: StaffRole
    is_active: bool


class StaffListResponse(BaseModel):
    items: list[StaffRead]


class StaffCreate(BaseModel):
    email: EmailStr
    name: str = Field(min_length=1, max_length=255)
    role: StaffRole
    password: str = Field(min_length=8, max_length=128)


class StaffUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    role: StaffRole | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=128)


# --- Admin payments ------------------------------------------------------


class PaymentRow(BaseModel):
    id: int
    order_number: str
    source: str  # WEBSITE | PAYMENT_REQUEST
    status: str  # held | captured | failed | refunded | cancelled
    amount_cents: int
    currency: str
    fee_cents: int | None  # from Stripe balance tx (null without Stripe)
    net_cents: int | None
    created_at: datetime.datetime


class PaymentKpis(BaseModel):
    gross_cents: int
    fees_cents: int
    refunds_cents: int
    net_cents: int


class PaymentsListResponse(BaseModel):
    kpis: PaymentKpis
    items: list[PaymentRow]


class HeldPayment(BaseModel):
    id: int
    order_number: str
    amount_cents: int
    currency: str
    created_at: datetime.datetime
    hold_expires_at: datetime.datetime


class HeldListResponse(BaseModel):
    items: list[HeldPayment]


class MonthlyReport(BaseModel):
    month: str
    filename: str
    csv: str


class Balance(BaseModel):
    available_cents: int
    pending_cents: int


class PayoutsResponse(BaseModel):
    items: list[dict[str, object]]
    balance: Balance


class DisputesResponse(BaseModel):
    items: list[dict[str, object]]


class ReviewsResponse(BaseModel):
    items: list[dict[str, object]]


# --- Uploads -------------------------------------------------------------


class UploadSignRequest(BaseModel):
    content_type: str = "image/jpeg"


class UploadSignResponse(BaseModel):
    upload_url: str
    public_url: str


# --- Dashboard & insights ------------------------------------------------


class DashboardKpis(BaseModel):
    revenue_today_cents: int
    orders_today: int
    on_time_pct: float
    photos_to_send: int


class GoogleSummary(BaseModel):
    clicks: int
    delta_pct: float
    orders_from_search: int


class RevenuePoint(BaseModel):
    day: str  # ISO date
    revenue_cents: int


class DashboardOrder(BaseModel):
    id: int
    number: str
    status: str
    recipient_name: str | None
    product: str | None = None
    delivery_date: datetime.date | None
    delivery_type: str
    delivery_shift: str | None
    delivery_area: str | None
    slot_start: datetime.datetime | None
    total_cents: int
    bouquet_photo: str | None


class DashboardResponse(BaseModel):
    kpis: DashboardKpis
    google: GoogleSummary
    revenue_series: list[RevenuePoint]
    schedule: list[DashboardOrder]
    pending_photos: list[DashboardOrder]


class SalesBreakdownItem(BaseModel):
    key: str
    revenue_cents: int
    orders: int


class SalesInsights(BaseModel):
    range_days: int
    revenue_series: list[RevenuePoint]
    by_occasion: list[SalesBreakdownItem]
    by_tier: list[SalesBreakdownItem]
    by_delivery_type: list[SalesBreakdownItem]
    by_country: list[SalesBreakdownItem]
    new_customers: int
    repeat_customers: int
    on_time_pct: float


class GdprDeleteRequest(BaseModel):
    email: EmailStr


class GdprDeleteResponse(BaseModel):
    anonymised: bool


class GdprExportResponse(BaseModel):
    customer: dict[str, object]
    recipients: list[dict[str, object]]
    orders: list[dict[str, object]]
    payment_requests: list[dict[str, object]]


class SeoInsights(BaseModel):
    # Backed by Google Search Console — empty until the GSC integration lands.
    kpis: list[dict[str, object]] = []
    clicks: list[int] = []
    impressions: list[int] = []
    queries: list[dict[str, object]] = []
    landing: list[dict[str, object]] = []
    keywords: list[dict[str, object]] = []
    connected: bool = False


# --- Customer accounts (storefront) --------------------------------------


class AccountRegister(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    country: str | None = Field(default=None, min_length=2, max_length=2)
    locale: str = Field(default="it", pattern="^(it|en)$")


class AccountLogin(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class AccountForgot(BaseModel):
    email: EmailStr


class AccountReset(BaseModel):
    token: str = Field(min_length=1, max_length=2048)
    password: str = Field(min_length=8, max_length=128)


class AccountMe(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str | None
    email: str | None
    phone: str | None
    country: str | None
    locale: str


class AccountOrderRead(BaseModel):
    number: str
    status: str
    created_at: datetime.datetime
    delivery_slot: str | None
    total_cents: int
    currency: str
    items: list[TrackItem]


class AccountOrderList(BaseModel):
    items: list[AccountOrderRead]


# --- Admin customers ------------------------------------------------------


class AdminCustomer(BaseModel):
    name: str | None
    email: str | None
    phone: str | None
    country: str | None
    locale: str
    has_account: bool
    orders: int
    spent_cents: int
    last_order_at: datetime.datetime | None
    joined_at: datetime.datetime


class AdminCustomerList(BaseModel):
    items: list[AdminCustomer]
    total: int
    accounts: int
