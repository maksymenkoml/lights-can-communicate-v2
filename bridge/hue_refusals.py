"""Requests outside the Hue contract: logged as unsupported, refused when enforced.

The contract (hue_contract) marks the routes a tested client uses as supported, and
``supported_requests`` adds narrower requests on a generic route (a pairing removal
on diyHue's generic v1 delete). Every other request passes to diyHue and is logged as
unsupported. With enforcement on (core.json ``gateway.hue_enforce``), an unsupported
write gets a Hue error and never reaches diyHue; reads always pass.
"""

WRITES = frozenset(("PUT", "POST", "DELETE", "PATCH"))


class Refusals:
    def __init__(self, contract):
        self.routes = {(route["rule"], route["method"]) for route in contract["routes"]
                       if route["supported"]}
        self.requests = contract.get("supported_requests", [])

    def supported(self, rule, method, view_args):
        """Whether the request (its Flask rule, method and arguments) is in the contract."""
        if rule is None:
            return False
        if method == "OPTIONS":
            return True
        method = "GET" if method == "HEAD" else method
        if (rule, method) in self.routes:
            return True
        return any(item["rule"] == rule and item["method"] == method
                   and all(view_args.get(key) == value
                           for key, value in item["view_args"].items())
                   for item in self.requests)

    def refused(self, rule, method, view_args):
        """Whether enforcement refuses the request: a served, unsupported write."""
        return rule is not None and method in WRITES and not self.supported(rule, method,
                                                                             view_args)


def refusal(path, method):
    """``(body, status)`` of a refusal in the format of the API that ``path`` belongs to."""
    if path.startswith("/api/"):
        # The address a Hue bridge reports: the path after the key, never the key.
        address = "/" + "/".join(path.split("/")[3:])
        return [{"error": {"type": 4, "address": address,
                           "description": f"method, {method}, not available for resource, "
                                          f"{address}"}}], 200
    return {"data": [], "errors": [{"description": f"method, {method}, not available for "
                                                   f"resource, {path}"}]}, 405
