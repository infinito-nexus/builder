import contextlib
import ipaddress
import threading

PLACES_OF_ONE = 2


class Busy(Exception):
    pass


def _network(address):
    """
    Args:
        address: the address of a visitor.

    Returns:
        What one visitor can not change at will: the address in IPv4, the
        first half of it in IPv6, and a text that is no address as it is.
    """
    try:
        known = ipaddress.ip_address(address)
    except ValueError:
        return address
    if known.version == 4:
        return str(known)
    return str(known.ipv4_mapped) if known.ipv4_mapped else int(known) >> 64


class Turns:
    """
    Args:
        waiting: how many visitors may wait while a role is built.
    """

    def __init__(self, waiting):
        self._waiting = waiting
        self._build = threading.Lock()
        self._guard = threading.Lock()
        self._places = []

    @contextlib.contextmanager
    def turn(self, visitor):
        """
        Args:
            visitor: the address of the visitor, None when the server knows none.

        Raises:
            Busy: every place is taken, or the visitor holds two already.
        """
        network = _network(visitor)
        with self._guard:
            if len(self._places) > self._waiting or (visitor and self._places.count(network) >= PLACES_OF_ONE):
                raise Busy
            self._places.append(network)
        try:
            with self._build:
                yield
        finally:
            with self._guard:
                self._places.remove(network)
