from fastapi import APIRouter, Depends

from core.auth import actor, allow
from core.roles import ARBITER, READ, REVIEWERS
from domain import review
from domain.schema import (Arbitration, OpenAdjudication, PublishBoard, Revocation, Verdict,
                           WithdrawBoard)

router = APIRouter(prefix='/review')


@router.get('/worklist')
def worklist(user=Depends(actor)):
    allow(user, READ)
    return review.worklist(user)


@router.get('/adjudications/{code}')
def adjudication_detail(code: str, user=Depends(actor)):
    allow(user, READ)
    return review.detail(code, user)


@router.get('/scoreboard')
def scoreboard(user=Depends(actor)):
    allow(user, READ)
    return review.board()


@router.post('/adjudications', status_code=201)
def open_adjudication(form: OpenAdjudication, user=Depends(actor)):
    allow(user, REVIEWERS)
    return review.open_adjudication(form, user)


@router.post('/verdicts', status_code=201)
def submit_verdict(form: Verdict, user=Depends(actor)):
    allow(user, REVIEWERS)
    return review.submit_verdict(form, user)


@router.post('/arbitrations', status_code=201)
def arbitrate(form: Arbitration, user=Depends(actor)):
    allow(user, ARBITER)
    return review.arbitrate(form, user)


@router.post('/revocations', status_code=201)
def revoke(form: Revocation, user=Depends(actor)):
    allow(user, ARBITER)
    return review.revoke(form, user)


@router.post('/scoreboard/publish', status_code=201)
def publish(form: PublishBoard, user=Depends(actor)):
    allow(user, ARBITER)
    return review.publish(form, user)


@router.post('/scoreboard/withdraw', status_code=201)
def withdraw(form: WithdrawBoard, user=Depends(actor)):
    allow(user, ARBITER)
    return review.withdraw_scoreboard(form, user)
