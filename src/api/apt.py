from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.orm import Session
from urllib.parse import quote
import io
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from openpyxl.utils import get_column_letter
from src.database.session import get_db
from src.database.models import AptBuilding, AptUnit, AptSetting
from src.api.auth import get_session

router = APIRouter()


def _require_admin(request: Request):
    s = get_session(request.cookies.get("session_token"))
    if not s or not s["is_admin"]:
        raise HTTPException(status_code=403)
    return s


def _get_minutes(db: Session) -> int:
    row = db.query(AptSetting).filter_by(key="provisional_minutes").first()
    return int(row.value) if row else 60


def _unit_dict(u: AptUnit, minutes: int) -> dict:
    remaining = None
    if u.status == "provisional" and u.provisional_at:
        exp = u.provisional_at.timestamp() + minutes * 60
        remaining = max(0, int(exp - datetime.now().timestamp()))
    return {
        "id": u.id,
        "building_id": u.building_id,
        "building_name": u.building_name,
        "floor": u.floor,
        "unit_pos": u.unit_pos,
        "label": u.label,
        "status": u.status,
        "provisional_at": u.provisional_at.isoformat() if u.provisional_at else None,
        "remaining_seconds": remaining,
        "note": u.note,
    }


# ── 설정 ────────────────────────────────────────────

@router.get("/settings")
def get_settings(db: Session = Depends(get_db)):
    row = db.query(AptSetting).filter_by(key="provisional_minutes").first()
    return {"provisional_minutes": int(row.value) if row else 60}


class SettingIn(BaseModel):
    provisional_minutes: int


@router.put("/settings")
def update_settings(data: SettingIn, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    if data.provisional_minutes < 1:
        raise HTTPException(status_code=400, detail="최소 1분")
    row = db.query(AptSetting).filter_by(key="provisional_minutes").first()
    if row:
        row.value = str(data.provisional_minutes)
    else:
        db.add(AptSetting(key="provisional_minutes", value=str(data.provisional_minutes)))
    db.commit()
    return {"provisional_minutes": data.provisional_minutes}


# ── 동 관리 ─────────────────────────────────────────

@router.get("/buildings")
def list_buildings(db: Session = Depends(get_db)):
    return [
        {"id": b.id, "name": b.name, "floors": b.floors, "units_per_floor": b.units_per_floor}
        for b in db.query(AptBuilding).order_by(AptBuilding.name).all()
    ]


class BuildingIn(BaseModel):
    name: str
    floors: int
    units_per_floor: int


@router.post("/buildings")
def create_building(data: BuildingIn, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    if data.floors < 1 or data.units_per_floor < 1:
        raise HTTPException(status_code=400, detail="층수/세대수는 1 이상")
    if db.query(AptBuilding).filter_by(name=data.name).first():
        raise HTTPException(status_code=409, detail="이미 존재하는 동 이름")
    b = AptBuilding(name=data.name, floors=data.floors, units_per_floor=data.units_per_floor)
    db.add(b)
    db.flush()
    for floor in range(data.floors, 0, -1):
        for pos in range(1, data.units_per_floor + 1):
            label = f"{floor}{pos:02d}호"
            db.add(AptUnit(
                building_id=b.id,
                building_name=data.name,
                floor=floor,
                unit_pos=pos,
                label=label,
                status="available",
            ))
    db.commit()
    return {"id": b.id, "name": b.name}


@router.delete("/buildings/{building_id}")
def delete_building(building_id: int, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    b = db.query(AptBuilding).filter_by(id=building_id).first()
    if not b:
        raise HTTPException(status_code=404)
    db.query(AptUnit).filter_by(building_id=building_id).delete()
    db.delete(b)
    db.commit()
    return {"success": True}


# ── 세대 조회 ────────────────────────────────────────

@router.get("/units")
def list_units(db: Session = Depends(get_db)):
    minutes = _get_minutes(db)
    units = db.query(AptUnit).order_by(AptUnit.building_name, AptUnit.floor.desc(), AptUnit.unit_pos).all()
    return [_unit_dict(u, minutes) for u in units]


# ── 세대 추가/삭제 ──────────────────────────────────

class UnitAddIn(BaseModel):
    building_id: int
    floor: int
    label: str


@router.post("/units")
def add_unit(data: UnitAddIn, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    b = db.query(AptBuilding).filter_by(id=data.building_id).first()
    if not b:
        raise HTTPException(status_code=404, detail="동을 찾을 수 없습니다")
    if not data.label.strip():
        raise HTTPException(status_code=400, detail="호수를 입력하세요")
    existing = db.query(AptUnit).filter_by(building_id=data.building_id, floor=data.floor).all()
    pos = max((u.unit_pos for u in existing), default=0) + 1
    u = AptUnit(
        building_id=data.building_id,
        building_name=b.name,
        floor=data.floor,
        unit_pos=pos,
        label=data.label.strip(),
        status="available",
    )
    db.add(u)
    db.commit()
    return _unit_dict(u, _get_minutes(db))


@router.delete("/units/{unit_id}")
def delete_unit(unit_id: int, request: Request, db: Session = Depends(get_db)):
    _require_admin(request)
    u = db.query(AptUnit).filter_by(id=unit_id).first()
    if not u:
        raise HTTPException(status_code=404)
    db.delete(u)
    db.commit()
    return {"success": True}


# ── 세대 상태 변경 ───────────────────────────────────

class UnitStatusIn(BaseModel):
    status: str
    note: str = ""


@router.put("/units/{unit_id}")
def update_unit(unit_id: int, data: UnitStatusIn, request: Request, db: Session = Depends(get_db)):
    s = get_session(request.cookies.get("session_token"))
    if not s:
        raise HTTPException(status_code=401)
    valid = {"available", "provisional", "contracted", "general_sale"}
    if data.status not in valid:
        raise HTTPException(status_code=400, detail="잘못된 상태값")
    u = db.query(AptUnit).filter_by(id=unit_id).first()
    if not u:
        raise HTTPException(status_code=404)
    # 일반분양 잠금: 관리자만 변경 가능
    if (u.status == "general_sale" or data.status == "general_sale") and not s["is_admin"]:
        raise HTTPException(status_code=403, detail="일반분양 세대는 관리자만 변경할 수 있습니다")
    u.status = data.status
    u.note = data.note
    u.provisional_at = datetime.now() if data.status == "provisional" else None
    db.commit()
    return _unit_dict(u, _get_minutes(db))


# ── 전체 저장 (Excel 내보내기) ───────────────────────

STATUS_KO = {
    "available":   "미계약",
    "provisional": "가계약",
    "contracted":  "계약완료",
    "general_sale":"일반분양",
}
STATUS_COLOR = {
    "available":    "F9FAFB",
    "provisional":  "FEF9C3",
    "contracted":   "FEE2E2",
    "general_sale": "F3F4F6",
}

H_FILL   = PatternFill("solid", fgColor="1E3A5F")
H_FONT   = Font(bold=True, color="FFFFFF", size=10)
BD_SIDE  = Side(style="thin", color="DDDDDD")
CELL_BD  = Border(left=BD_SIDE, right=BD_SIDE, top=BD_SIDE, bottom=BD_SIDE)
CTR      = Alignment(horizontal="center", vertical="center")
LFT      = Alignment(horizontal="left",   vertical="center")


@router.get("/export")
def export_excel(request: Request, db: Session = Depends(get_db)):
    s = get_session(request.cookies.get("session_token"))
    if not s:
        raise HTTPException(status_code=401)

    minutes = _get_minutes(db)
    units   = db.query(AptUnit).order_by(
        AptUnit.building_name, AptUnit.floor.desc(), AptUnit.unit_pos
    ).all()
    buildings = db.query(AptBuilding).order_by(AptBuilding.name).all()

    wb = Workbook()

    # ── 시트1: 세대 현황 ─────────────────────────────
    ws = wb.active
    ws.title = "세대현황"
    ws.freeze_panes = "A2"
    headers = ["동", "층", "호수", "상태", "가계약시작", "비고"]
    for ci, h in enumerate(headers, 1):
        c = ws.cell(row=1, column=ci, value=h)
        c.fill = H_FILL; c.font = H_FONT
        c.border = CELL_BD; c.alignment = CTR
    ws.row_dimensions[1].height = 20

    for ri, u in enumerate(units, 2):
        status_ko = STATUS_KO.get(u.status, u.status)
        row_fill  = PatternFill("solid", fgColor=STATUS_COLOR.get(u.status, "FFFFFF"))
        vals = [
            u.building_name, u.floor, u.label, status_ko,
            u.provisional_at.strftime("%Y-%m-%d %H:%M") if u.provisional_at else "",
            u.note or "",
        ]
        for ci, v in enumerate(vals, 1):
            c = ws.cell(row=ri, column=ci, value=v)
            c.fill = row_fill; c.border = CELL_BD
            c.alignment = CTR if ci <= 3 else LFT
            c.font = Font(size=10)

    for ci in range(1, len(headers) + 1):
        w = max(len(str(ws.cell(r, ci).value or "")) for r in range(1, len(units)+2))
        ws.column_dimensions[get_column_letter(ci)].width = min(w + 4, 30)

    # ── 시트2: 통계 요약 ─────────────────────────────
    ws2 = wb.create_sheet("통계요약")
    total    = len(units)
    general  = sum(1 for u in units if u.status == "general_sale")
    org      = total - general
    prov     = sum(1 for u in units if u.status == "provisional")
    cont     = sum(1 for u in units if u.status == "contracted")
    avail    = sum(1 for u in units if u.status == "available")
    rate     = round(cont / org * 100, 1) if org > 0 else 0

    rows2 = [
        ("저장 일시", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        ("전체 세대", total),
        ("일반분양", general),
        ("조직분양 소계", org),
        ("  가계약", prov),
        ("  계약완료", cont),
        ("  미계약", avail),
        ("계약률 (조직분양 기준)", f"{rate}%"),
    ]
    for ri, (k, v) in enumerate(rows2, 1):
        ws2.cell(ri, 1, k).font  = Font(bold=True, size=10)
        ws2.cell(ri, 2, v).font  = Font(size=10)
    ws2.column_dimensions["A"].width = 26
    ws2.column_dimensions["B"].width = 22

    buf = io.BytesIO()
    wb.save(buf)
    fname = f"분양현황_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx"
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


# ── 만료 체크 (스케줄러 호출용) ──────────────────────

def expire_provisional(db: Session):
    minutes = _get_minutes(db)
    now = datetime.now()
    expired = db.query(AptUnit).filter(
        AptUnit.status == "provisional",
        AptUnit.provisional_at.isnot(None),
    ).all()
    count = 0
    for u in expired:
        elapsed = (now - u.provisional_at).total_seconds()
        if elapsed >= minutes * 60:
            u.status = "available"
            u.provisional_at = None
            count += 1
    if count:
        db.commit()
    return count
