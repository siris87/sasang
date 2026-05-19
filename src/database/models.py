from sqlalchemy import Column, Integer, String, Boolean, DateTime, ForeignKey
from sqlalchemy.orm import declarative_base

Base = declarative_base()


class User(Base):
    __tablename__ = "users"
    id            = Column(Integer, primary_key=True, autoincrement=True)
    username      = Column(String(50), unique=True, nullable=False)
    password_hash = Column(String(128), nullable=False)
    is_admin      = Column(Boolean, default=False)


class AptBuilding(Base):
    __tablename__ = "apt_buildings"
    id             = Column(Integer, primary_key=True, autoincrement=True)
    name           = Column(String(20), unique=True, nullable=False)
    floors         = Column(Integer, nullable=False)
    units_per_floor = Column(Integer, nullable=False)


class AptUnit(Base):
    __tablename__ = "apt_units"
    id            = Column(Integer, primary_key=True, autoincrement=True)
    building_id   = Column(Integer, ForeignKey("apt_buildings.id", ondelete="CASCADE"), nullable=False)
    building_name = Column(String(20), nullable=False)
    floor         = Column(Integer, nullable=False)
    unit_pos      = Column(Integer, nullable=False)
    label         = Column(String(20), nullable=False)
    status        = Column(String(20), default="available")
    provisional_at = Column(DateTime, nullable=True)
    note          = Column(String(200), default="")


class AptSetting(Base):
    __tablename__ = "apt_settings"
    id    = Column(Integer, primary_key=True, autoincrement=True)
    key   = Column(String(50), unique=True, nullable=False)
    value = Column(String(200), nullable=False)
