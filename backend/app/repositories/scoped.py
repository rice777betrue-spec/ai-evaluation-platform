from sqlalchemy import select, func
from fastapi import HTTPException


def one(db, model, pid, ident):
    row = db.scalar(select(model).filter_by(project_id=pid, id=ident))
    if row is None:
        raise HTTPException(404, "Resource not found")
    return row


def rows(db, model, pid, *, order=None, **filters):
    stmt = select(model).filter_by(project_id=pid, **filters)
    return list(db.scalars(stmt.order_by(order if order is not None else model.id)))


def add(db, model, pid, **values):
    row = model(project_id=pid, **values)
    db.add(row)
    db.flush()
    return row


def next_number(db, model, pid, **filters):
    return 1 + (
        db.scalar(select(func.max(model.number)).filter_by(project_id=pid, **filters))
        or 0
    )
