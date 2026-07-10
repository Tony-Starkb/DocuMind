


import bcrypt


def password_to_hash(userpassword: str):
	salt = bcrypt.gensalt(rounds=12)
	return bcrypt.hashpw(userpassword.encode('utf-8'), salt).decode('utf-8')


def validate_password_hash(userpassword: str, passwordhash: str):
	return bcrypt.checkpw(
		userpassword.encode('utf-8'),
		passwordhash.encode('utf-8')
	)
 