"""Define a base client for interacting with Bradford White Connect."""

import json
import logging
from typing import Dict, List, Optional
from urllib.parse import urlparse

import aiohttp

# trunk-ignore(mypy/import-untyped)
# trunk-ignore(mypy/note)
import pytz
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_fixed,
)

from .constants import (
    BRADFORD_WHITE_APP_ID,
    BRADFORD_WHITE_APP_SECRET,
    BradfordWhiteConnectHeatingModes,
)
from .exceptions import (
    BradfordWhiteConnectAuthenticationError,
    BradfordWhiteConnectUnknownException,
)
from .types import Device, Property, PropertyWrapper

logger = logging.getLogger(__name__)

# Ayla field API hosts used by the Bradford White Connect mobile app.
_ADS_FIELD_HOST = "ads-field.aylanetworks.com"
_USER_FIELD_HOST = "user-field.aylanetworks.com"
_SIGN_IN_URL = f"https://{_USER_FIELD_HOST}/users/sign_in.json"


class BradfordWhiteConnectClient:
    token: Optional[str] = None

    def __init__(
        self,
        email: str,
        password: str,
        session: Optional[aiohttp.ClientSession] = None,
    ):
        self.email = email
        self.password = password
        # Guards against re-entrant authenticate() which previously caused
        # RecursionError when sign-in itself returned 401.
        self._authenticating = False

        if session is None:
            self.session = aiohttp.ClientSession()
        else:
            self.session = session

    @staticmethod
    def _is_sign_in_url(uri: str) -> bool:
        """Return True if *uri* is the Ayla sign-in endpoint."""
        path = urlparse(uri).path.rstrip("/")
        return path.endswith("/users/sign_in.json")

    def generate_headers(
        self,
        additional_headers: Optional[Dict[str, str]] = None,
        *,
        host: str = _ADS_FIELD_HOST,
        include_auth: bool = True,
    ) -> Dict[str, str]:
        """
        Generate headers for the HTTP request.

        Args:
            additional_headers: Extra headers merged over the defaults.
            host: Value for the Host header (must match the request target).
            include_auth: When True and a token is stored, attach it.

        Returns:
            Dict[str, str]: The generated headers.
        """
        headers = {
            "Host": host,
            "accept": "*/*",
            "user-agent": "BWConnect/1.2.6 (iPhone; iOS 17.5.1; Scale/3.00)",
            "accept-language": "en;q=1, am-US;q=0.9",
        }

        if include_auth and self.token:
            headers["authorization"] = f"auth_token {self.token}"

        if additional_headers:
            headers.update(additional_headers)

        return headers

    async def _handle_unauthorized(
        self,
        uri: str,
        headers: Dict[str, str],
        retrying_after_login: bool,
    ) -> Dict[str, str]:
        """
        Handle a 401 response by re-authenticating once.

        Returns updated headers containing the new token.

        Raises:
            BradfordWhiteConnectAuthenticationError: On sign-in failures or
                re-entrant authenticate attempts.
            BradfordWhiteConnectUnknownException: If still unauthorized after
                a successful re-login.
        """
        # Never attempt re-auth for the login endpoint itself — that used to
        # recurse infinitely (authenticate → http_post → authenticate → …).
        if self._is_sign_in_url(uri) or self._authenticating:
            raise BradfordWhiteConnectAuthenticationError(
                f"Authentication failed (HTTP 401) for {uri}"
            )

        if retrying_after_login:
            raise BradfordWhiteConnectUnknownException(
                "Received status code 401 after logging in"
            )

        logger.debug("Token may be expired - retrying login")
        await self.authenticate()
        headers = dict(headers)
        headers["authorization"] = f"auth_token {self.token}"
        return headers

    @retry(
        retry=retry_if_exception_type(BradfordWhiteConnectUnknownException),
        reraise=True,
        wait=wait_fixed(10),
        stop=stop_after_attempt(6),
        before_sleep=before_sleep_log(logger, logging.DEBUG),
    )
    async def http_get_request(
        self,
        uri: str,
        headers: Dict[str, str],
        params: Optional[Dict[str, str]] = None,
        retrying_after_login: bool = False,
    ) -> str:
        """
        Sends an HTTP GET request to the specified URI with the given headers.

        Args:
            uri (str): The URI to send the GET request to.
            headers (Dict[str, str]): The headers to include in the request.
            params (Dict[str, str], optional): The query parameters to include
            retrying_after_login (bool, optional): Indicates whether the
            request is being retried after logging in. Defaults to False.

        Returns:
            str: The response body as a string.

        Raises:
            BradfordWhiteConnectAuthenticationError: If authentication fails.
            BradfordWhiteConnectUnknownException: If a 401 status code is
            received after logging in. requests.exceptions.HTTPError: If a
            non-2xx status code is received.
        """
        async with self.session.get(uri, headers=headers, params=params) as response:
            if response.status == 401:
                headers = await self._handle_unauthorized(
                    uri, headers, retrying_after_login
                )
                return await self.http_get_request(
                    uri, headers, params, retrying_after_login=True
                )

            response.raise_for_status()
            return await response.json()

    async def http_post_request(
        self, uri, headers, data, retrying_after_login: bool = False
    ):
        """
        Sends an HTTP POST request to the specified URI.

        Args:
            uri (str): The URI to send the request to.
            headers (dict): The headers to include in the request.
            data (dict): The data to include in the request body.
            retrying_after_login (bool, optional): Indicates whether
            the request is being retried after logging in. Defaults to False.

        Returns:
            dict: The JSON response from the server.

        Raises:
            BradfordWhiteConnectAuthenticationError: If authentication fails.
            BradfordWhiteConnectUnknownException: If a 401 status code is
            received after logging in. requests.exceptions.HTTPError:
            If a non-401 status code is received.
        """
        async with self.session.post(uri, headers=headers, data=data) as response:
            if response.status == 401:
                headers = await self._handle_unauthorized(
                    uri, headers, retrying_after_login
                )
                return await self.http_post_request(
                    uri, headers, data, retrying_after_login=True
                )

            response.raise_for_status()
            return await response.json()

    async def get_devices(self):
        headers = self.generate_headers()

        url = "https://ads-field.aylanetworks.com" "/apiv1/devices.json"
        responseJson = await self.http_get_request(url, headers=headers)

        # Map to Device class
        return [Device(**item["device"]) for item in responseJson]

    async def get_device_properties(self, device: Device) -> List[PropertyWrapper]:
        """
        This function retrieves the properties of a given device.

        Parameters:
        device (Device): The device for which to retrieve the properties.

        Returns:
        List[PropertyWrapper]: A list of PropertyWrapper instances, each wrapping a Property object representing a property of the device.

        The function sends a GET request to the Ayla Networks API, specifically to the endpoint for retrieving the properties of a device.
        The response from the API is expected to be a JSON object, which is then parsed and mapped to Property objects.
        Each Property object is then wrapped in a PropertyWrapper instance, and the function returns a list of these instances.
        """
        headers = self.generate_headers()

        url = (
            f"https://ads-field.aylanetworks.com"
            f"/apiv1/dsns/{device.dsn}/properties.json"
        )
        responseJson = await self.http_get_request(url, headers=headers)

        # Map to PropertyWrapper class
        return [PropertyWrapper(Property(**item["property"])) for item in responseJson]

    async def set_device_heat_mode(
        self, device, mode: BradfordWhiteConnectHeatingModes
    ):
        additional_headers = {
            "content-type": "application/json",
            "x-ayla-source": "Mobile",
        }
        headers = self.generate_headers(additional_headers)

        data = {"datapoint": {"value": mode}}

        url = (
            f"https://ads-field.aylanetworks.com"
            f"/apiv1/dsns/{device.dsn}/properties/"
            f"set_heat_mode_{mode}/datapoints.json"
        )

        return await self.http_post_request(
            url,
            headers=headers,
            data=json.dumps(data),
        )

    async def update_device_set_point(self, device, value):
        additional_headers = {
            "content-type": "application/json",
            "x-ayla-source": "Mobile",
        }

        headers = self.generate_headers(additional_headers)

        data = {"datapoint": {"value": value}}

        url = (
            f"https://ads-field.aylanetworks.com"
            f"/apiv1/dsns/{device.dsn}/properties/"
            f"water_setpoint_in/datapoints.json"
        )

        await self.http_post_request(
            url,
            headers=headers,
            data=json.dumps(data),
        )

    async def get_yearly_energy(self, device: Device, type, start_date, end_date):
        additional_headers = {
            "accept": "application/json,description",
        }

        headers = self.generate_headers(additional_headers)

        params = {
            "per_page": 0,
            "paginated": "true",
            "is_forward_page": "true",
            "filter[created_at_since_date]": start_date.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "filter[created_at_end_date]": end_date.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }

        url = (
            f"https://ads-field.aylanetworks.com/apiv1/dsns/"
            f"{device.dsn}/properties/daily_{type}e/datapoints"
        )
        response = await self.http_get_request(url, headers, params)

        total = 0.0

        for item in response["datapoints"]:
            value_left = float(item["datapoint"]["value"].split(":")[0])
            total += value_left

        return total

    async def get_yearly_hpe(self, device: Device, start_date, end_date):
        return await self.get_yearly_energy(device, "hp", start_date, end_date)

    async def get_yearly_ree(self, device: Device, start_date, end_date):
        return await self.get_yearly_energy(device, "re", start_date, end_date)

    async def get_hourly_energy_usage(self, device: Device, type, start_date, end_date):
        additional_headers = {
            "accept": "application/json,description",
        }

        headers = self.generate_headers(additional_headers)

        params = {
            "per_page": 24,
            "is_forward_page": "true",
            "paginated": "true",
            "filter[created_at_since_date]": start_date.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "filter[created_at_end_date]": end_date.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }

        url = f"https://ads-field.aylanetworks.com/apiv1/dsns/{device.dsn}/properties/{type}_energy/datapoints"
        total_energy_usage = 0.0
        while url:
            response = await self.http_get_request(url, headers, params)
            # print(response)
            for item in response["datapoints"]:
                print(item)
                value_left = float(item["datapoint"]["value"].split(":")[0])
                total_energy_usage += value_left
            url = response.get("next_page_url")

        return total_energy_usage

    async def get_hourly_hpe(self, device: Device, start_date, end_date):
        return await self.get_hourly_energy_usage(device, "hp", start_date, end_date)

    async def get_hourly_ree(self, device: Device, start_date, end_date):
        return await self.get_hourly_energy_usage(device, "re", start_date, end_date)

    async def get_total_energy_usage_for_day(self, device: Device, type, date):
        """
        Asynchronously retrieves the total energy usage for a specific device and type over a given day.

        Args:
            device (Device): The device for which to retrieve energy usage.
            type: The type of energy usage to retrieve. Must be either "hp" or "re".
            date (datetime): The date for which to retrieve the total energy usage.

        Returns:
            The total energy usage for the specified device and type over the given day.

        """
        start_date = date.replace(hour=0, minute=0, second=0, microsecond=0)
        end_date = date.replace(hour=23, minute=59, second=59, microsecond=999999)

        # convert the start and end dates to utc
        start_date = start_date.astimezone(pytz.utc)
        end_date = end_date.astimezone(pytz.utc)

        return await self.get_hourly_energy_usage(device, type, start_date, end_date)

    async def authenticate(self):
        """
        Authenticates the client with the server.

        Sign-in is performed with a direct POST (not via http_post_request) so
        a 401 from the login endpoint cannot re-enter this method and recurse.

        Raises:
            BradfordWhiteConnectAuthenticationError: If authentication fails.

        Returns:
            None
        """
        if self._authenticating:
            raise BradfordWhiteConnectAuthenticationError(
                "Authentication already in progress"
            )

        self._authenticating = True
        try:
            # Do not force a Host header — let aiohttp set it from the URL.
            # Never attach a stale token to login.
            headers = {
                "accept": "*/*",
                "content-type": "application/json",
                "user-agent": "BWConnect/1.2.6 (iPhone; iOS 17.5.1; Scale/3.00)",
                "accept-language": "en;q=1, am-US;q=0.9",
            }

            # Normalize email the way the mobile app / Ayla expect.
            email = (self.email or "").strip()
            password = self.password or ""

            data = {
                "user": {
                    "email": email,
                    "application": {
                        "app_id": BRADFORD_WHITE_APP_ID,
                        "app_secret": BRADFORD_WHITE_APP_SECRET,
                    },
                    "password": password,
                }
            }

            async with self.session.post(
                _SIGN_IN_URL,
                headers=headers,
                data=json.dumps(data),
            ) as response:
                if response.status in (401, 403):
                    body = (await response.text()).strip()
                    # Prefer Ayla's human-readable error when present.
                    detail = body
                    try:
                        parsed = json.loads(body) if body else {}
                        detail = parsed.get("error") or body
                    except json.JSONDecodeError:
                        pass
                    logger.warning(
                        "Bradford White Connect sign-in rejected (HTTP %s): %s",
                        response.status,
                        detail,
                    )
                    raise BradfordWhiteConnectAuthenticationError(
                        f"Auth failed (HTTP {response.status}): {detail}"
                    )

                response.raise_for_status()
                response_json = await response.json()

            if response_json.get("access_token") is None:
                raise BradfordWhiteConnectAuthenticationError(
                    "Auth failed: response missing access_token"
                )

            self.token = response_json["access_token"]
            logger.debug("Bradford White Connect sign-in succeeded")
        finally:
            self._authenticating = False
