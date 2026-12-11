"""适配器集合。"""
from .article import ArticleAdapter
from .ctrip import CtripAdapter
from .ctrip_hotel import CtripHotelAdapter
from .qunar import QunarAdapter
from .tongcheng import TongchengAdapter

ADAPTERS = {
    "qunar": QunarAdapter,
    "tongcheng": TongchengAdapter,
    "ctrip": CtripAdapter,
    "ctrip_hotel": CtripHotelAdapter,
    "article": ArticleAdapter,
}

__all__ = ["ADAPTERS", "QunarAdapter", "TongchengAdapter", "CtripAdapter",
           "CtripHotelAdapter", "ArticleAdapter"]
