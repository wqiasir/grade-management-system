"""复查申请与删除入口共享的事务锁。"""
from sqlalchemy import select, update

from .extensions import db


def lock_row(model, row_id):
    # UPDATE 同时获得 SQLite 写锁和其他数据库的行锁，直到事务结束。
    result = db.session.execute(update(model).where(model.id == row_id).values(id=model.id),
                                execution_options={"synchronize_session": False})
    if not result.rowcount:
        return None
    return db.session.scalar(select(model).where(model.id == row_id).with_for_update()
                             .execution_options(populate_existing=True))
