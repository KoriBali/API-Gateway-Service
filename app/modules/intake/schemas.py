from datetime import datetime, date

from pydantic import Field, model_validator

from app.utils.base_schema import CamelBaseModel
from app.database.models.intake import (
    BrandLine,
    RequestStatus,
    RequestType,
    DesignType,
    RequestClassification,
    DesignOrigin,
    CoverSourceKind,
)
from app.database.models.calculation_object import FoundationType
from app.modules.assignment.schemas import AssignmentCreate
from app.database.models.drawing import (
    DrawingType,
    SurfaceTreatmentOption,
    PlatingType,
    PaintingType,
)



def _reject_null(model: CamelBaseModel, fields: tuple[str, ...]):
    """Tolak `null` eksplisit untuk kolom wajib (422, bukan 500 dari DB)."""
    for field in fields:
        if field in model.model_fields_set and getattr(model, field) is None:
            raise ValueError(f"{type(model).model_fields[field].alias or field} cannot be null")
    return model



# ===== Project =====
class ProjectCreate(CamelBaseModel):
    request_form: BrandLine
    scope_code: str = Field(default="", max_length=50)
    pj_no: str = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def _check_scope_code(self):
        if self.request_form == BrandLine.ys and self.scope_code != "":
            raise ValueError("scopeCode must be empty for a YS project")
        if self.request_form == BrandLine.yp and self.scope_code == "":
            raise ValueError("scopeCode is required for a YP project")
        return self



# ===== Tabel tambahan, finish (dipakai create dan patch) =====
class SharedDetailsWrite(CamelBaseModel):
    scheduled_delivery_date: str | None = Field(default=None, max_length=100)
    delivery_quantity: int | None = Field(default=None, ge=0)
    requester_pic_name: str | None = Field(default=None, max_length=120)
    # Referensi dari cover. Nilai aktualnya di drawing conditions.
    drawing_type: DrawingType | None = None
    # Teks berpilihan: label Inggris dari form (None, A1, ..., DXF, DWG) atau isian bebas.
    paper_size: str | None = Field(default=None, max_length=50)
    is_cad_data_requested: bool | None = None
    cad_format: str | None = Field(default=None, max_length=50)

    @model_validator(mode="before")
    @classmethod
    def _reject_region(cls, data):
        # Field tak dikenal biasanya diabaikan diam-diam. regionId ditolak eksplisit,
        # supaya client lama tidak mengira region tersimpan di sini.
        if isinstance(data, dict) and ({"regionId", "region_id"} & data.keys()):
            raise ValueError(
                "regionId is no longer part of sharedDetails; "
                "define it with POST /api/requests/{id}/drawing-conditions"
            )
        return data


# requesting_department_code nullable di DB, tetapi wajib di form intake YP.
_YP_NOT_NULL = (
    "requesting_department_code",
    "calc_strength", "calc_design",
    "scope_main_member", "scope_joint", "scope_foundation",
    "drafting_tracing", "drafting_design",
)


class YpDetailsWrite(CamelBaseModel):
    requesting_department_code: str | None = Field(default=None, min_length=1, max_length=50)
    record_no: str | None = Field(default=None, max_length=100)
    department_code: str | None = Field(default=None, max_length=50)
    brand_mark: BrandLine | None = None
    tail_code: str | None = Field(default=None, max_length=10)
    calc_strength: bool | None = None
    calc_design: bool | None = None
    scope_main_member: bool | None = None
    scope_joint: bool | None = None
    scope_foundation: bool | None = None
    scope_other: str | None = Field(default=None, max_length=200)
    drafting_tracing: bool | None = None
    drafting_design: bool | None = None
    submission_destination_1: str | None = Field(default=None, max_length=200)
    submission_destination_2: str | None = Field(default=None, max_length=200)
    submission_destination_3: str | None = Field(default=None, max_length=200)
    has_competitor: bool | None = None
    design_origin: DesignOrigin | None = None
    # Teks berpilihan: label Inggris dari form atau isian bebas.
    schedule_flexibility: str | None = Field(default=None, max_length=200)
    paper_frame: str | None = Field(default=None, max_length=100)
    finished_copies: int | None = Field(default=None, ge=0)
    plating_proviso: str | None = None

    @model_validator(mode="after")
    def _not_null(self):
        return _reject_null(self, _YP_NOT_NULL)


class YsDetailsWrite(CamelBaseModel):
    receipt_no: str | None = Field(default=None, max_length=100)
    # Referensi dari cover. Ukuran pondasi dalam mm.
    material_text: str | None = Field(default=None, max_length=200)
    foundation_type: FoundationType | None = None
    foundation_width_x: float | None = Field(default=None, gt=0)
    foundation_width_y: float | None = Field(default=None, gt=0)
    embedment_depth: float | None = Field(default=None, gt=0)
    design_standard_text: str | None = Field(default=None, max_length=200)
    wind_speed_text: str | None = Field(default=None, max_length=200)
    opening_height: str | None = Field(default=None, max_length=100)
    concrete_strength: str | None = Field(default=None, max_length=200)
    # Catatan
    opening_direction_note: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _reject_material_id(cls, data):
        # Field tak dikenal biasanya diabaikan diam-diam. materialId ditolak eksplisit,
        # supaya client lama tidak mengira material tersimpan di sini.
        if isinstance(data, dict) and ({"materialId", "material_id"} & data.keys()):
            raise ValueError(
                "materialId is no longer part of ysDetails; "
                "keep the cover text in materialText and choose the material in the calculation input"
            )
        return data


class FinishWrite(CamelBaseModel):
    treatment_option: SurfaceTreatmentOption | None = None
    plating_type: PlatingType | None = None
    plating_spec: str | None = Field(default=None, max_length=100)
    painting_type: PaintingType | None = None
    color_name: str | None = Field(default=None, max_length=100)
    munsell_value: str | None = Field(default=None, max_length=50)
    color_code: str | None = Field(default=None, max_length=50)


# ===== Kondisi per work type (langkah define sesudah request dibuat) =====
class CalculationConditionsCreate(CamelBaseModel):
    design_standard_id: str = Field(min_length=1)
    wind_speed: float | None = Field(default=None, gt=0)
    air_density: float = Field(gt=0)
    # Kondisi seismik. Wajib terisi untuk menghitung design standard yang memakainya (New JIL).
    horizontal_acceleration: float | None = Field(default=None, gt=0)
    response_ratio: float | None = Field(default=None, gt=0)


class CalculationConditionsUpdate(CamelBaseModel):
    design_standard_id: str | None = Field(default=None, min_length=1)
    wind_speed: float | None = Field(default=None, gt=0)
    air_density: float | None = Field(default=None, gt=0)
    horizontal_acceleration: float | None = Field(default=None, gt=0)
    response_ratio: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _not_null(self):
        return _reject_null(self, ("design_standard_id", "air_density"))


class DrawingConditionsCreate(CamelBaseModel):
    region_id: str = Field(min_length=1)
    drawing_type: DrawingType


class DrawingConditionsUpdate(CamelBaseModel):
    region_id: str | None = Field(default=None, min_length=1)
    drawing_type: DrawingType | None = None

    @model_validator(mode="after")
    def _not_null(self):
        return _reject_null(self, ("region_id", "drawing_type"))


# ===== Request =====
# Key kondisi yang ditolak di body create (camelCase dan snake_case).
_CONDITION_KEYS = frozenset({
    "conditions",
    "calculationConditions", "calculation_conditions",
    "drawingConditions", "drawing_conditions",
})

# Dipakai juga oleh PATCH di router, yang membandingkan dengan nilai tersimpan.
DUE_BEFORE_REQUEST_DATE = "dueDate cannot be earlier than requestDate"

# request_no, subject, due_date nullable di DB tetapi wajib di form intake.
_REQUEST_NOT_NULL = (
    "pole_category_id", "request_no", "pj_no", "request_type", "design_type",
    "request_classification", "subject", "request_date", "due_date",
    "requesting_department_name",
)


class RequestCreate(CamelBaseModel):
    brand_line: BrandLine
    project_id: str | None = Field(default=None, min_length=1)
    pole_category_id: str = Field(min_length=1)

    request_no: str = Field(min_length=1, max_length=100)
    pj_no: str = Field(min_length=1, max_length=100)

    request_type: RequestType
    design_type: DesignType
    request_classification: RequestClassification

    subject: str = Field(min_length=1, max_length=200)
    request_date: date
    due_date: date
    requesting_department_name: str = Field(min_length=1, max_length=200)
    notes: str | None = None

    shared_details: SharedDetailsWrite | None = None
    yp_details: YpDetailsWrite | None = None
    ys_details: YsDetailsWrite | None = None
    finish: FinishWrite | None = None
    assignments: list[AssignmentCreate] = Field(default_factory=list, max_length=20)
    # File dari POST /api/requests/cover-extract, disimpan sebagai cover request ini.
    cover_upload_id: str | None = Field(default=None, min_length=1)

    @model_validator(mode="before")
    @classmethod
    def _reject_conditions(cls, data):
        # Kondisi didefinisikan sesudah request dibuat. Ditolak eksplisit, bukan diabaikan
        # diam-diam, supaya client tidak mengira kondisinya tersimpan.
        if isinstance(data, dict) and (_CONDITION_KEYS & data.keys()):
            raise ValueError(
                "conditions cannot be sent when creating a request; define them with "
                "POST /api/requests/{id}/calculation-conditions or /drawing-conditions"
            )
        return data

    @model_validator(mode="after")
    def _check_form(self):

        if self.brand_line == BrandLine.yp and self.ys_details is not None:
            raise ValueError("ysDetails is only allowed for a YS request")
        if self.brand_line == BrandLine.yp and self.cover_upload_id is not None:
            raise ValueError("coverUploadId is only allowed for a YS request")
        if self.brand_line == BrandLine.ys and self.yp_details is not None:
            raise ValueError("ypDetails is only allowed for a YP request")
        if self.brand_line == BrandLine.yp and (
            self.yp_details is None or self.yp_details.requesting_department_code is None
        ):
            raise ValueError("ypDetails.requestingDepartmentCode is required for a YP request")
        if self.due_date < self.request_date:
            raise ValueError(DUE_BEFORE_REQUEST_DATE)
        return self



class RequestUpdate(CamelBaseModel):
    # brand_line sengaja tidak ada: form dikunci sejak request dibuat.
    project_id: str | None = Field(default=None, min_length=1)
    pole_category_id: str | None = Field(default=None, min_length=1)
    request_no: str | None = Field(default=None, min_length=1, max_length=100)
    pj_no: str | None = Field(default=None, min_length=1, max_length=100)
    request_type: RequestType | None = None
    design_type: DesignType | None = None
    request_classification: RequestClassification | None = None
    subject: str | None = Field(default=None, min_length=1, max_length=200)
    request_date: date | None = None
    due_date: date | None = None
    requesting_department_name: str | None = Field(default=None, min_length=1, max_length=200)
    notes: str | None = None

    @model_validator(mode="after")
    def _not_null(self):
        return _reject_null(self, _REQUEST_NOT_NULL)



# ===== Output =====
class ProjectRead(CamelBaseModel):
    id: str
    request_form: BrandLine
    scope_code: str
    pj_no: str
    is_placeholder: bool


class SharedDetailsRead(CamelBaseModel):
    id: str
    scheduled_delivery_date: str | None = None
    delivery_quantity: int | None = None
    requester_pic_name: str | None = None
    drawing_type: DrawingType | None = None
    paper_size: str | None = None
    is_cad_data_requested: bool | None = None
    cad_format: str | None = None


class YpDetailsRead(CamelBaseModel):
    id: str
    requesting_department_code: str | None = None
    record_no: str | None = None
    department_code: str | None = None
    brand_mark: BrandLine | None = None
    tail_code: str | None = None
    calc_strength: bool
    calc_design: bool
    scope_main_member: bool
    scope_joint: bool
    scope_foundation: bool
    scope_other: str | None = None
    drafting_tracing: bool
    drafting_design: bool
    submission_destination_1: str | None = None
    submission_destination_2: str | None = None
    submission_destination_3: str | None = None
    has_competitor: bool | None = None
    design_origin: DesignOrigin | None = None
    schedule_flexibility: str | None = None
    paper_frame: str | None = None
    finished_copies: int | None = None
    plating_proviso: str | None = None


class YsDetailsRead(CamelBaseModel):
    id: str
    receipt_no: str | None = None
    material_text: str | None = None
    foundation_type: FoundationType | None = None
    foundation_width_x: float | None = None
    foundation_width_y: float | None = None
    embedment_depth: float | None = None
    design_standard_text: str | None = None
    wind_speed_text: str | None = None
    opening_height: str | None = None
    concrete_strength: str | None = None
    opening_direction_note: str | None = None


class FinishRead(CamelBaseModel):
    id: str
    treatment_option: SurfaceTreatmentOption | None = None
    plating_type: PlatingType | None = None
    plating_spec: str | None = None
    painting_type: PaintingType | None = None
    color_name: str | None = None
    munsell_value: str | None = None
    color_code: str | None = None


class CalculationConditionsRead(CamelBaseModel):
    id: str
    design_standard_id: str
    wind_speed: float | None = None
    air_density: float
    horizontal_acceleration: float | None = None
    response_ratio: float | None = None


class DrawingConditionsRead(CamelBaseModel):
    id: str
    region_id: str
    drawing_type: DrawingType



class RequestRead(CamelBaseModel):
    id: str
    brand_line: BrandLine
    project_id: str | None = None
    responsible_department_id: str
    created_by_user_id: str
    pole_category_id: str
    status: RequestStatus
    request_no: str | None = None
    pj_no: str
    request_type: RequestType
    design_type: DesignType
    request_classification: RequestClassification
    subject: str | None = None
    request_date: date
    due_date: date | None = None
    requesting_department_name: str
    notes: str | None = None
    # Terisi = request dibuat dari Salesforce; field intake-nya hanya bisa diubah di Salesforce.
    salesforce_record_id: str | None = None
    history_no: str | None = None
    external_ref: str | None = None
    created_at: datetime
    updated_at: datetime


class RequestDetailRead(RequestRead):
    shared_details: SharedDetailsRead | None = None
    yp_details: YpDetailsRead | None = None
    ys_details: YsDetailsRead | None = None
    finish: FinishRead | None = None
    # null sampai kondisi work type itu didefinisikan
    calculation_conditions: CalculationConditionsRead | None = None
    drawing_conditions: DrawingConditionsRead | None = None



# ===== Cek nomor request (図番 YP) =====
class RequestNoSegments(CamelBaseModel):
    scope_code: str
    tail_code: str
    pj_no: str
    record_no: str | None = None


class RequestNoDuplicate(CamelBaseModel):
    id: str
    brand_line: BrandLine
    status: RequestStatus
    subject: str | None = None
    created_at: datetime


class RequestNoCheckRead(CamelBaseModel):
    request_no: str
    matches_pattern: bool
    segments: RequestNoSegments | None = None
    project_id: str | None = None
    warnings: list[str]
    duplicate_count: int
    duplicates: list[RequestNoDuplicate]


# ===== Cover extract =====
class CoverSource(CamelBaseModel):
    kind: CoverSourceKind
    template: str
    page: int | None = None
    sheet: str | None = None
    file_name: str


class CoverSharedDetailsDraft(CamelBaseModel):
    scheduled_delivery_date: str | None = None
    delivery_quantity: int | None = None
    requester_pic_name: str | None = None
    drawing_type: DrawingType | None = None
    paper_size: str | None = None
    is_cad_data_requested: bool | None = None
    cad_format: str | None = None


class CoverYsDetailsDraft(CamelBaseModel):
    receipt_no: str | None = None
    material_text: str | None = None
    foundation_type: FoundationType | None = None
    foundation_width_x: float | None = None
    foundation_width_y: float | None = None
    embedment_depth: float | None = None
    design_standard_text: str | None = None
    wind_speed_text: str | None = None
    opening_height: str | None = None
    concrete_strength: str | None = None
    opening_direction_note: str | None = None


class CoverDraft(CamelBaseModel):
    """Isi cover dalam bentuk body POST /api/requests. Semua boleh kosong; field yang tidak
    tercetak di cover (projectId, poleCategoryId, assignments, finish) tidak ada di sini."""
    brand_line: BrandLine
    request_no: str | None = None
    pj_no: str | None = None
    request_type: RequestType | None = None
    design_type: DesignType | None = None
    request_classification: RequestClassification | None = None
    subject: str | None = None
    request_date: date | None = None
    due_date: date | None = None
    requesting_department_name: str | None = None
    notes: str | None = None
    shared_details: CoverSharedDetailsDraft
    ys_details: CoverYsDetailsDraft


class CoverWarning(CamelBaseModel):
    code: str
    field: str


class CoverHints(CamelBaseModel):
    project_id: str | None = None
    request_no_duplicate_count: int
    request_no_duplicates: list[RequestNoDuplicate]


class CoverExtractRead(CamelBaseModel):
    cover_upload_id: str
    source: CoverSource
    draft: CoverDraft
    warnings: list[CoverWarning]
    raw: dict[str, str]
    hints: CoverHints
