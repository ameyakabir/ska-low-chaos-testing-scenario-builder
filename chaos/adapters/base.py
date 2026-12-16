from abc import ABC, abstractmethod
from typing import Dict, Any


class SubsystemAdapter(ABC):
    name: str

    @abstractmethod
    def health(self) -> Dict[str, Any]:
        raise NotImplementedError
