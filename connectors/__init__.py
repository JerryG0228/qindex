"""naive/connectors 에서 가져온 REST 커넥터 + Composio(학습자 본인 계정으로 REST 를 대신 부른다, docs/14).
서비스 등록표(연결 방식·범위)는 connect.PROVIDERS 다."""
from .base import Connector, Document
from .gdrive import Drive
from .github import GitHub
from .notion import Notion
from .slack import Slack
from .composio import Composio, NotLoggedIn, Transport, Unauthorized
