"""Chats, their live event stream and the files their runs wrote."""
from __future__ import annotations

import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from platform_api.config import Settings
from platform_api.db import SessionLocal, User
from platform_api.deps import current_user, get_db, run_queue, settings, tools
from platform_api.schemas import ChatModelIn, NewConversation, NewMessage
from platform_api.services import conversations as convs
from platform_api.tools import Tool
from platform_api.web_security import file_response_headers

router = APIRouter(prefix="/api/conversations", tags=["conversations"])

POLL_S = 0.6
KEEPALIVE_S = 15.0


@router.get("")
def list_conversations(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    return convs.list_for(db, user)


@router.post("")
def create_conversation(body: NewConversation, user: User = Depends(current_user), db: Session = Depends(get_db),
                        queue=Depends(run_queue), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    conv, run = convs.create(db, queue, all_tools, user, body.skillId, body.text, body.model)
    return {"id": conv.id, "runId": run.id}


@router.put("/{cid}/model")
def set_model(cid: str, body: ChatModelIn, user: User = Depends(current_user), db: Session = Depends(get_db),
              all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    return convs.set_model(db, all_tools, user, cid, body.model)


@router.post("/tests")
def create_test_chat(body: NewConversation, user: User = Depends(current_user), db: Session = Depends(get_db),
                     queue=Depends(run_queue), s: Settings = Depends(settings)) -> dict:
    """A private test chat on the draft of tool skillId."""
    conv, run = convs.create_test(db, queue, s, user, body.skillId, body.text)
    return {"id": conv.id, "runId": run.id}


@router.post("/builds")
def create_build_chat(body: NewConversation, user: User = Depends(current_user), db: Session = Depends(get_db),
                      queue=Depends(run_queue), all_tools: dict[str, Tool] = Depends(tools)) -> dict:
    """A chat with the tool builder about the draft of tool skillId."""
    conv, run = convs.create_build(db, queue, all_tools, user, body.skillId, body.text)
    return {"id": conv.id, "runId": run.id}


@router.post("/{cid}/messages")
def send_message(cid: str, body: NewMessage, user: User = Depends(current_user), db: Session = Depends(get_db),
                 queue=Depends(run_queue), all_tools: dict[str, Tool] = Depends(tools),
                 s: Settings = Depends(settings)) -> dict:
    run = convs.send(db, queue, all_tools, user, cid, body.text, s)
    return {"id": cid, "runId": run.id}


@router.get("/{cid}")
def get_conversation(cid: str, user: User = Depends(current_user), db: Session = Depends(get_db),
                     queue=Depends(run_queue)) -> dict:
    return convs.detail(db, queue, convs.get_own(db, user, cid))


@router.get("/{cid}/events")
async def stream_events(cid: str, request: Request, after: int = 0, user: User = Depends(current_user),
                        queue=Depends(run_queue)) -> StreamingResponse:
    def check() -> None:
        with SessionLocal() as db:
            convs.get_own(db, user, cid)

    def fetch(last: int):
        with SessionLocal() as db:
            return convs.events_after(db, cid, last)

    await run_in_threadpool(check)

    async def gen():
        last, idle = after, 0.0
        yield "retry: 2000\n\n"
        while not await request.is_disconnected():
            rows = await run_in_threadpool(fetch, last)
            for eid, kind, payload, run_id in rows:
                last = eid
                yield f"id: {eid}\nevent: {kind}\ndata: {json.dumps({**payload, 'runId': run_id})}\n\n"
            if rows:
                idle = 0.0
            else:
                idle += POLL_S
                if idle >= KEEPALIVE_S:
                    yield ": keep-alive\n\n"
                    idle = 0.0
                if not queue.is_busy(cid) and after >= 0:
                    # Nothing running and nothing new: tell the client it can close.
                    yield "event: idle\ndata: {}\n\n"
                    return
            await asyncio.sleep(POLL_S)

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/{cid}/files")
def list_files(cid: str, user: User = Depends(current_user), db: Session = Depends(get_db),
               s: Settings = Depends(settings)) -> list[dict]:
    convs.get_own(db, user, cid)
    return convs.list_files(s.data_dir, cid)


@router.get("/{cid}/files/{name}")
def get_file(cid: str, name: str, download: bool = False, user: User = Depends(current_user),
             db: Session = Depends(get_db), s: Settings = Depends(settings)) -> FileResponse:
    convs.get_own(db, user, cid)
    path = convs.file_path(s.data_dir, cid, name)
    media, disposition, headers = file_response_headers(path, download)
    return FileResponse(path, media_type=media, filename=name, content_disposition_type=disposition, headers=headers)


@router.delete("/{cid}")
def archive_conversation(cid: str, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    convs.archive(db, user, cid)
    return {"ok": True}
