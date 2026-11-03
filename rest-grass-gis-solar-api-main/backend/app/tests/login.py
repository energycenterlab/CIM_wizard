import requests

BASE_URL = 'http://localhost:8088/api/v3'  # Replace with the actual base URL of the API

def get_user_role(username, password):
    """
    First authenticates the user and then infers their role by testing API endpoints.

    Args:
        username (str): The username for authentication.
        password (str): The password for authentication.

    Returns:
        str: The inferred user role or a message indicating authentication failure.
    """
    # Step 1: Check for successful authentication
    print("Attempting to authenticate...")
    try:
        # Use a user-level endpoint to check for authentication and get initial response
        response = requests.get(f'{BASE_URL}/api_log/{username}', auth=(username, password))
        
        if response.status_code == 401:
            return "Authentication failed: Invalid username or password."
        
    except requests.exceptions.RequestException as e:
        return f"An error occurred during authentication: {e}"
        
    print("Authentication successful. Proceeding to determine user role.")

    # Step 2: If authenticated, infer user role by testing permissions for 'admin'
    # Check for 'admin' role, which is a higher permission level
    try:
        response_admin = requests.get(f'{BASE_URL}/api_key', auth=(username, password))
        if response_admin.status_code == 200:
            return "User role is 'admin'."
    except requests.exceptions.RequestException:
        pass  # Ignore this error and continue

    # Step 3: If not 'admin', the successful authentication call confirms 'user' role
    if response.status_code == 200:
        return "User role is at least 'user'."
        
    return "Could not determine user role. The user may have a different, undefined role."

# --- Example Usage ---
user_name = 'superadmin'
user_password = 'superadmin123'

role = get_user_role(user_name, user_password)
print(role)