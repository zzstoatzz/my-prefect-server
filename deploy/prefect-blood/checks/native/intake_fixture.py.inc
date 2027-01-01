from mps.github import IssueOrPR,IssueRef
from mps.likes import LikedPost,LikeRecord
from mps.email import EmailItem
from mps.tangled import TangledItem

def fetch(name,cmd):
    mode=(root/"mode").read_text()
    with (root/"calls").open("a") as f:
        print(name,file=f)
    if name in mode.split():
        raise TimeoutError
    now=dt.datetime.now(dt.UTC).isoformat()
    ref=IssueRef(repo="example/repo",number=1,subject_type="Issue")
    if name in ("github","recheck"):
        batch=ingest.IssueBatch(items=[IssueOrPR(repo=ref.repo,number=1,type="Issue",state="open")],unreachable=[ref] if mode=="partial" else [])
        records[name]=batch if name=="recheck" else batch.items
        return {"n":1,"partial":bool(batch.unreachable)}
    if name=="notifications":
        assert cmd["unread"]==(mode!="all")
    rows={
        "notifications":ref,"authored":ref,
        "email":EmailItem(message_id="mail",subject="title",sender_name="name",sender_address="address",snippet="text",received_at=now,unread=True),
        "likes":LikeRecord("like","post",now),
        "posts":LikedPost("post","handle","did","text",now,now),
        "tangled":TangledItem(repo="example",kind="issue",url="url",at_uri="uri",author_did="did",author_handle="handle",created_at=now)
    }
    records[name]=[rows[name]]
    return {"n":1}
