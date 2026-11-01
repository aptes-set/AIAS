"""AI 中台路由层。"""

from .health import router as health
from .search import router as search
from .analyze import router as analyze
from .chat import router as chat
from .batch import router as batch
from .intel import router as intel
from .dev_mindset import router as dev_mindset
from .expert_signal import router as expert_signal
from .dataflow import router as dataflow
from .psychology import router as psychology
from .contribution import router as contribution
from .models import router as models
from .agent import router as agent
from .cve import router as cve
from .ai_security import router as ai_security
from .intent import router as intent
from .research import router as research
from .knowledge import router as knowledge
from .plan import router as plan
from .domains import router as domains
from .ctf import router as ctf
from .artifact import router as artifact
