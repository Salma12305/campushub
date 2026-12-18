-- CampusHub tables (MySQL syntax; db.py converts it for SQLite automatically)

CREATE TABLE IF NOT EXISTS users (
  id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(120) NOT NULL,
  email VARCHAR(190) NOT NULL UNIQUE,
  password_hash VARCHAR(255) NOT NULL,
  role VARCHAR(20) NOT NULL DEFAULT 'student',
  student_no VARCHAR(40),
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS lecturer_courses (
  user_id INT NOT NULL,
  course_code VARCHAR(20) NOT NULL,
  PRIMARY KEY (user_id, course_code)
);

CREATE TABLE IF NOT EXISTS items (
  id INT AUTO_INCREMENT PRIMARY KEY,
  user_id INT NOT NULL,
  type VARCHAR(10) NOT NULL,
  title VARCHAR(200) NOT NULL,
  category VARCHAR(50) NOT NULL,
  building VARCHAR(80) NOT NULL,
  item_date DATE NOT NULL,
  description TEXT,
  photo_key VARCHAR(300),
  status VARCHAR(20) NOT NULL DEFAULT 'open',
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS matches (
  id INT AUTO_INCREMENT PRIMARY KEY,
  lost_id INT NOT NULL,
  found_id INT NOT NULL,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (lost_id, found_id)
);

CREATE TABLE IF NOT EXISTS halls (
  id INT AUTO_INCREMENT PRIMARY KEY,
  name VARCHAR(80) NOT NULL UNIQUE,
  capacity INT NOT NULL
);

CREATE TABLE IF NOT EXISTS exams (
  id INT AUTO_INCREMENT PRIMARY KEY,
  course_code VARCHAR(20) NOT NULL,
  title VARCHAR(200) NOT NULL,
  exam_date DATE NOT NULL,
  start_time VARCHAR(5) NOT NULL,
  lecturer_id INT NOT NULL,
  csv_key VARCHAR(300),
  seated_at DATETIME NULL
);

CREATE TABLE IF NOT EXISTS exam_students (
  exam_id INT NOT NULL,
  student_no VARCHAR(40) NOT NULL,
  name VARCHAR(120) NOT NULL,
  email VARCHAR(190) NOT NULL,
  PRIMARY KEY (exam_id, student_no)
);

CREATE TABLE IF NOT EXISTS seats (
  exam_id INT NOT NULL,
  student_no VARCHAR(40) NOT NULL,
  hall_id INT NOT NULL,
  seat_no INT NOT NULL,
  PRIMARY KEY (exam_id, student_no),
  UNIQUE (exam_id, hall_id, seat_no)
);

CREATE TABLE IF NOT EXISTS notes (
  id INT AUTO_INCREMENT PRIMARY KEY,
  course_code VARCHAR(20) NOT NULL,
  uploader_id INT NOT NULL,
  title VARCHAR(200) NOT NULL,
  s3_key VARCHAR(400) NOT NULL,
  status VARCHAR(20) NOT NULL DEFAULT 'pending',
  upvotes INT NOT NULL DEFAULT 0,
  created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS follows (
  user_id INT NOT NULL,
  course_code VARCHAR(20) NOT NULL,
  PRIMARY KEY (user_id, course_code)
);

CREATE TABLE IF NOT EXISTS votes (
  user_id INT NOT NULL,
  note_id INT NOT NULL,
  PRIMARY KEY (user_id, note_id)
);
