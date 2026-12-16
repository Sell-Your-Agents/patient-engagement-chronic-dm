"""Indian names on calls: the speech-to-text name boost, and the misheard-name matcher.

Two jobs, one set of name lists (below: male, female, unisex and surnames, each in alphabetical order):
1. STT_KEYTERMS: a short list of common names sent to Deepgram, so it hears them right (stt_service.py).
2. IndianNameMatcher: fixes names Deepgram still gets wrong (below).
The same lists tell a patient's gender from their name (gender_inference.py).

Phone audio (8 kHz) often turns Indian names into English-looking words: "sir ish" for Suresh,
"lux me" for Lakshmi, "bouncy" for Vamsi. After the agent asks for a name, the caller's reply is
checked against a list of Indian names by sound (a consonant "sound key") and by spelling. If a word
looks like a misheard name, the agent gets a private hint (never spoken) with the likely names.

The agent still reads the name back and asks "is that correct?" (see PATIENT NAME in
inbound_prompts.py), so a wrong suggestion is caught by the caller; nothing is ever saved from here.

Usage:
    from app.services.agent.indian_name_matcher import name_matcher
    name_matcher.match_name("Tarfik")            # [("Karthik", 0.8), ...]
    name_matcher.build_llm_name_hint("sir ish")  # "NAME CHECK: ... 'sir ish' may be Suresh ..."
"""
import re
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Tuple

# ==============================================================================
# 1. NAME LISTS
# ==============================================================================

# Every name in its usual English spelling, each list in alphabetical order. A name goes in one list only.
# gender_inference.py uses these lists to tell a patient's gender from their name.

# Male first names
MALE_NAMES: List[str] = [
    'Aadesh', 'Aadil', 'Aakash', 'Aamir', 'Aarav', 'Aaron', 'Aaryan', 'Aashish', 'Abdul', 'Abdullah', 'Abel',
    'Abhay', 'Abhilash', 'Abhinav', 'Abhishek', 'Abraham', 'Adarsh', 'Adil', 'Aditya', 'Advait', 'Aftab', 'Ahmed',
    'Ajay', 'Ajesh', 'Ajit', 'Akash', 'Akbar', 'Akhil', 'Akhilesh', 'Akram', 'Akshay', 'Alam', 'Alan', 'Albert',
    'Alex', 'Alexander', 'Alfred', 'Ali', 'Allen', 'Alok', 'Altaf', 'Alvin', 'Aman', 'Amar', 'Amarjeet', 'Amarnath',
    'Ameer', 'Amit', 'Amitabh', 'Amjad', 'Amogh', 'Amrit', 'Amritpal', 'Anand', 'Ananth', 'Andrew', 'Anil',
    'Anirban', 'Anirudh', 'Anish', 'Anjan', 'Anjaneyulu', 'Ankit', 'Ankur', 'Ankush', 'Anmol', 'Anoop', 'Ansar',
    'Ansh', 'Anshul', 'Anshuman', 'Anthony', 'Antony', 'Anudeep', 'Anup', 'Anupam', 'Anurag', 'Anwar', 'Apparao',
    'Aravind', 'Arbaz', 'Arif', 'Arindam', 'Arjun', 'Armaan', 'Arnold', 'Arpit', 'Arshad', 'Arthur', 'Arun',
    'Arvind', 'Aryan', 'Asad', 'Ashfaq', 'Ashish', 'Ashok', 'Ashraf', 'Ashutosh', 'Ashwin', 'Asif', 'Aslam',
    'Atharva', 'Atif', 'Atul', 'Augustine', 'Austin', 'Avinash', 'Avtar', 'Ayaz', 'Ayush', 'Ayushman', 'Azad',
    'Azhar', 'Azim', 'Bablu', 'Babu', 'Baburao', 'Badal', 'Bahadur', 'Balaji', 'Balaram', 'Balbir', 'Baldev',
    'Baljit', 'Balram', 'Balwant', 'Banwari', 'Basant', 'Bashir', 'Benjamin', 'Benny', 'Benson', 'Bernard',
    'Bhagat', 'Bhagwan', 'Bharat', 'Bharath', 'Bhargav', 'Bhaskar', 'Bhavan', 'Bhavesh', 'Bhavin', 'Bheem', 'Bhola',
    'Bhupathi', 'Bhupendra', 'Bhupesh', 'Bhushan', 'Bijay', 'Biju', 'Bikash', 'Bikram', 'Bilal', 'Bimal', 'Binod',
    'Binu', 'Bipin', 'Birendra', 'Bobby', 'Bosco', 'Brian', 'Brijesh', 'Chaitanya', 'Chakradhar', 'Chakri',
    'Chandan', 'Chander', 'Chandrakant', 'Chandraprakash', 'Chandrasekhar', 'Charan', 'Charanjit', 'Charles',
    'Chetan', 'Chinna', 'Chirag', 'Chiranjeevi', 'Christopher', 'Clement', 'Cyril', 'Dalbir', 'Dalip', 'Damodar',
    'Daniel', 'Danish', 'Darshan', 'Dattatreya', 'David', 'Daya', 'Dayanand', 'Debashish', 'Debjit', 'Deepak',
    'Deepanshu', 'Dennis', 'Derek', 'Dev', 'Deva', 'Devendra', 'Devesh', 'Dhananjay', 'Dhanush', 'Dharma',
    'Dharmendra', 'Dheeraj', 'Dhruv', 'Dhruvil', 'Digvijay', 'Dilawar', 'Dildar', 'Dilip', 'Dinesh', 'Divakar',
    'Divyanshu', 'Diwakar', 'Dominic', 'Durgaprasad', 'Durgesh', 'Edward', 'Edwin', 'Ehsan', 'Ekansh', 'Elias',
    'Emmanuel', 'Eric', 'Eshwar', 'Faiz', 'Faizan', 'Farhan', 'Farooq', 'Felix', 'Fernando', 'Feroz', 'Firoz',
    'Francis', 'Gabriel', 'Gagan', 'Gajendra', 'Ganesh', 'Gangadhar', 'Gaurav', 'Gautam', 'George', 'Ghanshyam',
    'Gilbert', 'Giridhar', 'Girish', 'Gobind', 'Godwin', 'Gopal', 'Gopi', 'Gopikrishna', 'Gourav', 'Goutham',
    'Govardhan', 'Govind', 'Gregory', 'Gulshan', 'Gulzar', 'Gurbachan', 'Gurcharan', 'Gurjant', 'Gurnam',
    'Gursevak', 'Guru', 'Gurumurthy', 'Habib', 'Haider', 'Hameed', 'Hamid', 'Hanif', 'Hansraj', 'Hanuman', 'Hardik',
    'Harendra', 'Haresh', 'Hari', 'Harish', 'Harkirat', 'Harpal', 'Harsh', 'Harsha', 'Harshavardhan', 'Harshit',
    'Harshvardhan', 'Hasan', 'Hashim', 'Hemant', 'Hemanth', 'Henry', 'Himanshu', 'Hitesh', 'Hrithik', 'Hussain',
    'Ibrahim', 'Idris', 'Ikram', 'Iliyas', 'Imran', 'Inder', 'Inderpal', 'Indra', 'Indrajeet', 'Iqbal', 'Irfan',
    'Irshad', 'Isaac', 'Ishaan', 'Ishwar', 'Ismail', 'Jacob', 'Jafar', 'Jagadeesh', 'Jagadish', 'Jagan', 'Jagdeep',
    'Jagdish', 'Jagjit', 'Jagmohan', 'Jai', 'Jaideep', 'Jaipal', 'Jaiprakash', 'James', 'Janardhan', 'Jason',
    'Jaspal', 'Jaswant', 'Jaswanth', 'Javed', 'Jawahar', 'Jay', 'Jayakumar', 'Jayant', 'Jayanth', 'Jayaprakash',
    'Jayesh', 'Jeet', 'Jeetendra', 'Jeevan', 'Jerome', 'Jignesh', 'Jijo', 'Jinto', 'Jitendra', 'Jithin', 'Jobin',
    'Joel', 'Joginder', 'John', 'Johnson', 'Jomon', 'Jonathan', 'Jose', 'Joseph', 'Joshua', 'Jude', 'Junaid',
    'Justin', 'Kabir', 'Kailash', 'Kaleem', 'Kalpesh', 'Kalyan', 'Kamal', 'Kamalakar', 'Kamesh', 'Kamlesh',
    'Kamran', 'Kanhaiya', 'Kapil', 'Karam', 'Karamjit', 'Karan', 'Karim', 'Karthik', 'Karthikeya', 'Kartik',
    'Kartikeya', 'Kashif', 'Kasi', 'Kaushal', 'Kaushik', 'Keshav', 'Kevin', 'Keyur', 'Khalid', 'Khushwant',
    'Kishan', 'Kishore', 'Koti', 'Kranthi', 'Krishna', 'Krishnamraju', 'Krishnamurthy', 'Krunal', 'Kuldeep',
    'Kulwant', 'Kumar', 'Kunal', 'Kundan', 'Kushal', 'Lakshay', 'Lakshman', 'Lakshminarayana', 'Lalit', 'Lalith',
    'Lawrence', 'Laxman', 'Leo', 'Lijo', 'Lionel', 'Lokesh', 'Louis', 'Lucas', 'Luke', 'Madan', 'Madhav',
    'Madhusudhan', 'Mahavir', 'Mahendra', 'Mahesh', 'Mahipal', 'Majid', 'Malkeet', 'Malkiat', 'Mallesh',
    'Mallikarjun', 'Manan', 'Manav', 'Mangal', 'Manideep', 'Manikanta', 'Maninder', 'Manish', 'Manmohan', 'Manohar',
    'Manoj', 'Mansoor', 'Manu', 'Manuel', 'Mark', 'Martin', 'Maruthi', 'Mathew', 'Matthew', 'Mayank', 'Mehboob',
    'Mehul', 'Michael', 'Milind', 'Mitesh', 'Mithilesh', 'Mithun', 'Mohammad', 'Mohammed', 'Mohan', 'Mohanrao',
    'Mohit', 'Mohsin', 'Moin', 'Monu', 'Moses', 'Mouli', 'Mubarak', 'Mudassir', 'Mukesh', 'Mukhtar', 'Mukul',
    'Munish', 'Munna', 'Murali', 'Muralikrishna', 'Murari', 'Murtaza', 'Murthy', 'Mushtaq', 'Mustafa', 'Nadeem',
    'Naeem', 'Naga', 'Nagaraj', 'Nagaraju', 'Nagendra', 'Nagesh', 'Nageswararao', 'Nanda', 'Nandakishore', 'Nandan',
    'Narasimha', 'Narasimharao', 'Narayana', 'Narendra', 'Naresh', 'Naseem', 'Naseer', 'Nasir', 'Naveen', 'Navin',
    'Navneet', 'Nawab', 'Nazar', 'Neeraj', 'Nelson', 'Nicholas', 'Nihal', 'Nijo', 'Nikhil', 'Nilesh', 'Niranjan',
    'Nirmal', 'Nishant', 'Nishanth', 'Nithin', 'Nitin', 'Nizam', 'Noel', 'Om', 'Omkar', 'Omprakash', 'Oscar',
    'Osman', 'Padmanabhan', 'Pankaj', 'Paras', 'Paresh', 'Pargat', 'Parmod', 'Parth', 'Parvez', 'Patrick', 'Paul',
    'Pavan', 'Pavankumar', 'Pawan', 'Peter', 'Phani', 'Phanindra', 'Philip', 'Piyush', 'Prabhakar', 'Prabhat',
    'Prabhath', 'Prabhu', 'Pradeep', 'Pradyumna', 'Prafulla', 'Prahlad', 'Prajwal', 'Prakash', 'Pramod', 'Pranav',
    'Pranay', 'Prasad', 'Prashant', 'Prashanth', 'Pratap', 'Prateek', 'Pratyush', 'Praveen', 'Pravin', 'Prem',
    'Premkumar', 'Prince', 'Pritam', 'Prithvi', 'Puneet', 'Puneeth', 'Purushotham', 'Pushpendra', 'Qasim', 'Rafi',
    'Rafiq', 'Raghav', 'Raghava', 'Raghavendra', 'Raghu', 'Raghuram', 'Raghvendra', 'Rahim', 'Rahman', 'Rahul',
    'Raj', 'Raja', 'Rajan', 'Rajasekhar', 'Rajat', 'Rajdeep', 'Rajeev', 'Rajender', 'Rajendra', 'Rajesh',
    'Rajeshwar', 'Rajinder', 'Rajiv', 'Rajkumar', 'Rajneesh', 'Rajnish', 'Raju', 'Rakesh', 'Ram', 'Ramachandra',
    'Ramakrishna', 'Raman', 'Ramana', 'Ramanjaneyulu', 'Ramesh', 'Rameshwar', 'Ramkishan', 'Ramkumar', 'Ramlal',
    'Ramniwas', 'Rampal', 'Ramprakash', 'Ramu', 'Ramzan', 'Ranbir', 'Randeep', 'Randhir', 'Ranga', 'Rangarao',
    'Ranjeet', 'Ranjit', 'Ranjith', 'Ranveer', 'Ranvijay', 'Rasheed', 'Rashid', 'Ratan', 'Rathan', 'Ratnakar',
    'Ratnesh', 'Ravi', 'Ravichandra', 'Ravikumar', 'Ravinder', 'Ravindra', 'Ravish', 'Raviteja', 'Raymond', 'Raza',
    'Rehan', 'Richard', 'Rijo', 'Rinku', 'Rishabh', 'Rishi', 'Ritesh', 'Rithvik', 'Rizwan', 'Robert', 'Robin',
    'Rohan', 'Rohit', 'Roopesh', 'Roshan', 'Roy', 'Rudra', 'Rupesh', 'Rustam', 'Saad', 'Sabir', 'Sachin', 'Saddam',
    'Sadiq', 'Sagar', 'Sahil', 'Saicharan', 'Saif', 'Saikiran', 'Saikumar', 'Sainath', 'Saiprasad', 'Saiteja',
    'Sajid', 'Sajjad', 'Sajjan', 'Saju', 'Saketh', 'Saleem', 'Salim', 'Salman', 'Sameer', 'Samir', 'Samrat',
    'Samson', 'Samuel', 'Sandeep', 'Sanjay', 'Sanjeev', 'Sankalp', 'Sankar', 'Sankara', 'Santhosh', 'Santosh',
    'Sarabjit', 'Sarath', 'Saravanan', 'Sarfaraz', 'Sarvesh', 'Sasidhar', 'Satbir', 'Satish', 'Satnam', 'Satpal',
    'Sattar', 'Satyajit', 'Satyam', 'Satyanarayana', 'Satyaprasad', 'Satyendra', 'Saurabh', 'Sayantan', 'Sebastian',
    'Sekhar', 'Seshadri', 'Seshu', 'Shabir', 'Shadab', 'Shafi', 'Shahbaz', 'Shaheed', 'Shahid', 'Shahrukh',
    'Shailendra', 'Shailesh', 'Shaju', 'Shakeel', 'Shakir', 'Shambhu', 'Shameem', 'Shamim', 'Shamsher', 'Shankar',
    'Shanmukh', 'Shantanu', 'Sharad', 'Sharath', 'Sharik', 'Shashank', 'Shashikant', 'Shekhar', 'Sher', 'Shibu',
    'Shirish', 'Shishpal', 'Shiv', 'Shiva', 'Shivaji', 'Shivakumar', 'Shivam', 'Shivanand', 'Shivkumar', 'Shoaib',
    'Shravan', 'Shreyas', 'Shrikant', 'Shubham', 'Shubhankar', 'Shyam', 'Siddharth', 'Siddhartha', 'Sijo',
    'Sikandar', 'Simon', 'Sirish', 'Siva', 'Sivakumar', 'Sivaprasad', 'Sivaram', 'Sivareddy', 'Sohail', 'Sohan',
    'Solomon', 'Somasekhar', 'Someswar', 'Somnath', 'Sonu', 'Soumyadeep', 'Sourabh', 'Sourav', 'Sravan', 'Sreedhar',
    'Sreekanth', 'Sreenivas', 'Sreenivasulu', 'Sreeram', 'Sridhar', 'Srihari', 'Srikanth', 'Srinath', 'Srinivas',
    'Srinivasarao', 'Sriram', 'Stanley', 'Stephen', 'Subbarao', 'Subhash', 'Subhashish', 'Subin', 'Subodh',
    'Subrahmanyam', 'Subramanyam', 'Sudesh', 'Sudhakar', 'Sudheer', 'Sudhir', 'Suhail', 'Suhas', 'Sukhbir',
    'Sukhdev', 'Sukhjit', 'Suleman', 'Sultan', 'Sumanth', 'Sumit', 'Sundar', 'Sunder', 'Sunil', 'Suraj', 'Surender',
    'Surendra', 'Suresh', 'Surinder', 'Surya', 'Suryanarayana', 'Suryaprakash', 'Sushanth', 'Sushil', 'Swamy',
    'Swaran', 'Syed', 'Tahir', 'Tajinder', 'Talib', 'Tanmay', 'Tanveer', 'Tapan', 'Tapas', 'Tariq', 'Tarun',
    'Tathagata', 'Taufik', 'Taufiq', 'Tej', 'Tejas', 'Tejinder', 'Tejpal', 'Thakur', 'Thirupathi', 'Thomas',
    'Tilak', 'Tinku', 'Tirumala', 'Tirupati', 'Tony', 'Trilok', 'Trinath', 'Tushar', 'Uday', 'Udaykumar', 'Udit',
    'Umamahesh', 'Umar', 'Umesh', 'Upendra', 'Usman', 'Uttam', 'Vaibhav', 'Vamshi', 'Vamsi', 'Vamsikrishna',
    'Vardhan', 'Varghese', 'Varun', 'Vasant', 'Vasanth', 'Vasu', 'Vasudev', 'Ved', 'Vedprakash', 'Veer', 'Veera',
    'Veerabhadra', 'Veeraraju', 'Veerendra', 'Venkat', 'Venkata', 'Venkatachalam', 'Venkataramana', 'Venkatarao',
    'Venkatesh', 'Venkateswarlu', 'Venu', 'Venugopal', 'Victor', 'Vidyasagar', 'Vignesh', 'Vihaan', 'Vijay',
    'Vijayakumar', 'Vikas', 'Vikram', 'Vikramjit', 'Vikrant', 'Vimal', 'Vinay', 'Vinayak', 'Vincent', 'Vineet',
    'Vineeth', 'Vinith', 'Vinod', 'Vipin', 'Vipul', 'Virender', 'Virendra', 'Vishal', 'Vishnu', 'Vishwajeet',
    'Vishwanath', 'Vivek', 'Waseem', 'Wasim', 'William', 'Wilson', 'Xavier', 'Yadagiri', 'Yagnik', 'Yash',
    'Yashpal', 'Yashwant', 'Yashwanth', 'Yogendra', 'Yogesh', 'Yugandhar', 'Yunus', 'Yusuf', 'Zafar', 'Zaheer',
    'Zahid', 'Zaid', 'Zakir', 'Zeeshan', 'Zubair',
]

# Female first names, plus words that mark a woman in a full name (Devi, Kumari, Kaur, Begum)
FEMALE_NAMES: List[str] = [
    'Aachal', 'Aadhya', 'Aafreen', 'Aakanksha', 'Aaliya', 'Aaradhya', 'Aarti', 'Aarzoo', 'Aasha', 'Aashi', 'Aashna',
    'Aastha', 'Abha', 'Abhinaya', 'Abhirami', 'Aditi', 'Afreen', 'Afsana', 'Agnes', 'Aisha', 'Aishwarya',
    'Akanksha', 'Akhila', 'Akriti', 'Akshara', 'Akshaya', 'Aleena', 'Alekhya', 'Alice', 'Alisha', 'Alka', 'Amala',
    'Ambika', 'Amina', 'Amrita', 'Amrutha', 'Anagha', 'Anamika', 'Ananya', 'Anasuya', 'Anchal', 'Angela', 'Anita',
    'Anitha', 'Anjali', 'Anjana', 'Anju', 'Ankita', 'Ankitha', 'Ann', 'Anna', 'Annamma', 'Annapurna', 'Annie',
    'Anshika', 'Antara', 'Anu', 'Anubha', 'Anuhya', 'Anupama', 'Anuradha', 'Anusha', 'Anushka', 'Aparna', 'Apoorva',
    'Aradhana', 'Archana', 'Arifa', 'Arpita', 'Arti', 'Aruna', 'Arundhati', 'Asha', 'Ashima', 'Ashwini', 'Asma',
    'Avanthi', 'Avni', 'Ayesha', 'Babita', 'Bandana', 'Barkha', 'Basanti', 'Beena', 'Begum', 'Benazir',
    'Bhanupriya', 'Bharathi', 'Bhargavi', 'Bharti', 'Bhavana', 'Bhavani', 'Bhavya', 'Bhawna', 'Bhumika', 'Bibi',
    'Bimla', 'Bincy', 'Bindu', 'Binita', 'Brinda', 'Bushra', 'Catherine', 'Celine', 'Chaitra', 'Chanchal', 'Chanda',
    'Chandana', 'Chandini', 'Chandni', 'Chandrika', 'Charitha', 'Charu', 'Charulatha', 'Chaya', 'Chetna', 'Chhaya',
    'Chitra', 'Christina', 'Daisy', 'Daksha', 'Damini', 'Darshana', 'Debjani', 'Deepa', 'Deepali', 'Deepika',
    'Deepthi', 'Deepti', 'Devi', 'Devika', 'Dhanalakshmi', 'Dhanwanti', 'Dhanya', 'Dharani', 'Diksha', 'Dimple',
    'Disha', 'Divya', 'Dolly', 'Drashti', 'Ekta', 'Elizabeth', 'Eshwari', 'Esther', 'Farah', 'Farhana', 'Farida',
    'Fatima', 'Fauzia', 'Firdaus', 'Flora', 'Florence', 'Ganga', 'Gargi', 'Garima', 'Gauri', 'Gayathri', 'Gayatri',
    'Geeta', 'Geetanjali', 'Geetha', 'Geethanjali', 'Ghazala', 'Girija', 'Gloria', 'Gowri', 'Gowthami', 'Grace',
    'Gulnaz', 'Habiba', 'Hajra', 'Halima', 'Hameeda', 'Harika', 'Harini', 'Haritha', 'Harleen', 'Harshita',
    'Harshitha', 'Heena', 'Helen', 'Hema', 'Hemalatha', 'Hemangini', 'Hemlata', 'Hetal', 'Himabindu', 'Hina',
    'Huma', 'Indira', 'Indrani', 'Indu', 'Indumathi', 'Iram', 'Irene', 'Isha', 'Ishita', 'Ishrat', 'Jabeen',
    'Jacqueline', 'Jahanara', 'Jahnavi', 'Janki', 'Jasleen', 'Jasmeen', 'Jasmine', 'Jaya', 'Jayalakshmi',
    'Jayanthi', 'Jayanti', 'Jayasree', 'Jennifer', 'Jessy', 'Jhansi', 'Jhanvi', 'Jincy', 'Jisha', 'Jomol',
    'Josephine', 'Joshna', 'Juhi', 'Julie', 'Jyothi', 'Jyothsna', 'Jyoti', 'Kajal', 'Kajol', 'Kalpana', 'Kalyani',
    'Kamakshi', 'Kamala', 'Kameswari', 'Kamini', 'Kamla', 'Kanaka', 'Kanchan', 'Kanchana', 'Kanika', 'Kanta',
    'Kanya', 'Kareena', 'Karishma', 'Karthika', 'Kasturi', 'Kaur', 'Kaushalya', 'Kaveri', 'Kavita', 'Kavitha',
    'Kavya', 'Keerthana', 'Keerthi', 'Khatoon', 'Khushboo', 'Khushi', 'Kinjal', 'Kirti', 'Kokila', 'Komali',
    'Kousalya', 'Koyal', 'Krishnaveni', 'Kriti', 'Kritika', 'Krupa', 'Kshama', 'Kumari', 'Kumkum', 'Kusum',
    'Kusuma', 'Lajwanti', 'Lakshmi', 'Lakshmiprasanna', 'Lalita', 'Lalitha', 'Lasya', 'Lata', 'Latha', 'Latika',
    'Lavanya', 'Laxmi', 'Leela', 'Leelavathi', 'Leena', 'Lekha', 'Likitha', 'Lilly', 'Lissy', 'Lohitha', 'Lovely',
    'Lucy', 'Madhavi', 'Madhulika', 'Madhumathi', 'Madhumita', 'Madhuri', 'Maha', 'Mahalakshmi', 'Maheswari',
    'Mahima', 'Maimoona', 'Mala', 'Malathi', 'Malavika', 'Malini', 'Mallika', 'Mamatha', 'Mamta', 'Manasa',
    'Manasi', 'Mandakini', 'Mandira', 'Mangamma', 'Manisha', 'Manju', 'Manjula', 'Manogna', 'Manorama', 'Mansi',
    'Margaret', 'Maria', 'Mariam', 'Mary', 'Maryam', 'Maya', 'Meena', 'Meenakshi', 'Meenu', 'Meera', 'Megha',
    'Meghana', 'Mehak', 'Mehrunnisa', 'Menaka', 'Mercy', 'Merin', 'Mohini', 'Molly', 'Mona', 'Monica', 'Monika',
    'Mounika', 'Mridula', 'Mrudula', 'Mumtaz', 'Munni', 'Muskan', 'Nadia', 'Nafeesa', 'Nagalakshmi', 'Nagamani',
    'Nagma', 'Naina', 'Nalini', 'Namita', 'Namrata', 'Namratha', 'Nandini', 'Nargis', 'Nasreen', 'Navya', 'Nayana',
    'Nazia', 'Nazma', 'Neelam', 'Neelima', 'Neelu', 'Neena', 'Neeraja', 'Neeru', 'Neeta', 'Neetu', 'Neha', 'Nidhi',
    'Niharika', 'Nikhila', 'Nikita', 'Nikitha', 'Nilam', 'Nilofer', 'Nimmi', 'Nimrat', 'Nirali', 'Nirmala', 'Nisha',
    'Nishat', 'Nishitha', 'Nishtha', 'Nithya', 'Niti', 'Nitya', 'Nivedita', 'Niveditha', 'Noorjahan', 'Nusrat',
    'Padma', 'Padmaja', 'Padmavathi', 'Pallavi', 'Parul', 'Parvathi', 'Parveen', 'Pavani', 'Pavithra', 'Payal',
    'Philomena', 'Pinky', 'Pooja', 'Poojitha', 'Poonam', 'Poornima', 'Poulomi', 'Prabha', 'Prabhavathi', 'Prachi',
    'Pragathi', 'Pragati', 'Pragya', 'Prameela', 'Pramila', 'Pranathi', 'Pranavi', 'Pranitha', 'Prashanthi',
    'Prathima', 'Prathyusha', 'Pratibha', 'Pratima', 'Pravalika', 'Praveena', 'Preethi', 'Preeti', 'Prema',
    'Prerna', 'Priscilla', 'Priya', 'Priyanka', 'Puja', 'Punam', 'Purnima', 'Pushpa', 'Pushpalatha', 'Rabia',
    'Rachel', 'Rachna', 'Radha', 'Radhika', 'Ragini', 'Rajani', 'Rajashree', 'Rajeshwari', 'Rajeswari', 'Rajitha',
    'Rajni', 'Rajrani', 'Rakhi', 'Ramadevi', 'Ramani', 'Rameshwari', 'Ramya', 'Rani', 'Ranjana', 'Ranjani',
    'Ranjitha', 'Rashida', 'Rashmi', 'Rathna', 'Ravali', 'Ravalika', 'Raveena', 'Razia', 'Rebecca', 'Reema',
    'Reena', 'Reeta', 'Rehana', 'Rekha', 'Renu', 'Renuka', 'Reshma', 'Revathi', 'Rhea', 'Richa', 'Riddhi', 'Rihana',
    'Rima', 'Rimjhim', 'Rina', 'Rinki', 'Rishika', 'Rishitha', 'Rita', 'Ritika', 'Ritu', 'Rituparna', 'Riya',
    'Rizwana', 'Rohini', 'Roja', 'Roma', 'Roopa', 'Rosamma', 'Rose', 'Rosemary', 'Roshini', 'Roshni', 'Rosy',
    'Rubina', 'Ruby', 'Ruchi', 'Ruchika', 'Rukhsana', 'Rukhsar', 'Rukmini', 'Ruma', 'Rupa', 'Rupali', 'Ruth',
    'Saba', 'Sabina', 'Sabnam', 'Sadhana', 'Sadia', 'Saeeda', 'Sagarika', 'Sahasra', 'Sahithi', 'Saida', 'Sailaja',
    'Saima', 'Saira', 'Saisree', 'Sajida', 'Sakina', 'Sakshi', 'Salma', 'Samina', 'Samreen', 'Sana', 'Sanchita',
    'Sandhya', 'Sangeeta', 'Sangeetha', 'Sanjana', 'Sanjeeda', 'Santhi', 'Santhoshi', 'Sapna', 'Sarada', 'Sarah',
    'Sarala', 'Saraswathi', 'Sarika', 'Sarita', 'Saritha', 'Sarla', 'Saroj', 'Saroja', 'Sarojini', 'Sathvika',
    'Satyavathi', 'Saumya', 'Savita', 'Savitha', 'Savitri', 'Seema', 'Seetha', 'Shabana', 'Shabnam', 'Shagufta',
    'Shaheen', 'Shahnaz', 'Shaila', 'Shailaja', 'Shakeela', 'Shakuntala', 'Shalini', 'Shama', 'Shamala', 'Shanthi',
    'Shanti', 'Sharada', 'Sharanya', 'Sharda', 'Sharmila', 'Sheeba', 'Sheela', 'Sheetal', 'Shefali', 'Shehnaz',
    'Sherin', 'Shikha', 'Shilpa', 'Shirisha', 'Shivangi', 'Shivani', 'Shobha', 'Shraddha', 'Shravani', 'Shravya',
    'Shreya', 'Shrishti', 'Shruthi', 'Shruti', 'Shubhangi', 'Shweta', 'Shwetha', 'Siddhi', 'Siji', 'Simran',
    'Sincy', 'Sindhoora', 'Sindhu', 'Sindhuja', 'Sireesha', 'Sirisha', 'Sita', 'Sivani', 'Smita', 'Smitha', 'Sneha',
    'Snehalatha', 'Snehlata', 'Sofia', 'Sohini', 'Sonal', 'Sonali', 'Sonam', 'Sonia', 'Soniya', 'Sophia', 'Soumya',
    'Sowjanya', 'Sowmya', 'Spandana', 'Sravani', 'Sravanthi', 'Sreedevi', 'Sreeja', 'Sreelatha', 'Sreelekha',
    'Sreenidhi', 'Sreevani', 'Sridevi', 'Srilakshmi', 'Srilatha', 'Srishti', 'Srivalli', 'Srivani', 'Srividya',
    'Stella', 'Subbalakshmi', 'Subhadra', 'Subhashini', 'Sucheta', 'Suchitra', 'Sudha', 'Sudharani', 'Suguna',
    'Suhana', 'Suhasini', 'Sujata', 'Sujatha', 'Sukanya', 'Sulochana', 'Sultana', 'Sumalatha', 'Sumathi', 'Sumedha',
    'Sumitra', 'Sunaina', 'Sunanda', 'Suneeta', 'Sunita', 'Sunitha', 'Supriya', 'Surabhi', 'Suraiya', 'Surekha',
    'Susan', 'Susheela', 'Sushila', 'Sushma', 'Sushmitha', 'Swapna', 'Swarna', 'Swarnalatha', 'Swathi', 'Swati',
    'Sweta', 'Swetha', 'Tabassum', 'Tahira', 'Tamanna', 'Tanisha', 'Tanmayi', 'Tanu', 'Tanuja', 'Tanvi', 'Tara',
    'Tarannum', 'Taruna', 'Tasleem', 'Tasneem', 'Tejaswi', 'Tejaswini', 'Teresa', 'Thulasi', 'Trapti', 'Treesa',
    'Tripti', 'Trisha', 'Triveni', 'Tulasi', 'Tulsi', 'Udaya', 'Uma', 'Umadevi', 'Urmila', 'Urvashi', 'Usha',
    'Usharani', 'Uzma', 'Vaidehi', 'Vaishali', 'Vaishnavi', 'Vandana', 'Vani', 'Vanitha', 'Varalakshmi', 'Varsha',
    'Varshini', 'Vasantha', 'Vasavi', 'Vasundhara', 'Vedavathi', 'Veena', 'Vennela', 'Veronica', 'Vibha',
    'Victoria', 'Vidhi', 'Vidya', 'Vijaya', 'Vijayalakshmi', 'Vimala', 'Vimla', 'Vinaya', 'Vineela', 'Vinita',
    'Vinitha', 'Vinoda', 'Vishakha', 'Vishali', 'Vishnupriya', 'Yamini', 'Yamuna', 'Yashika', 'Yashoda', 'Yogita',
    'Zahida', 'Zainab', 'Zarina', 'Zeba', 'Zeenat', 'Zoya', 'Zubeida',
]

# First names used for both men and women; the gender then comes from the relation, what the
# caller said, or the caller's voice (see gender_inference.py)
UNISEX_NAMES: List[str] = [
    'Amandeep', 'Anshu', 'Bala', 'Baljeet', 'Balwinder', 'Bhanu', 'Chandra', 'Daljit', 'Durga', 'Gagandeep',
    'Gunjan', 'Gurdeep', 'Gurmeet', 'Gurpreet', 'Gurwinder', 'Harjeet', 'Harjinder', 'Harman', 'Harminder',
    'Harpreet', 'Harvinder', 'Inderjeet', 'Jaspreet', 'Jaswinder', 'Kamaljit', 'Kanak', 'Kiran', 'Komal',
    'Kulwinder', 'Lucky', 'Madhu', 'Mandeep', 'Mani', 'Manjeet', 'Manjit', 'Manpreet', 'Navdeep', 'Navjot', 'Noor',
    'Paramjeet', 'Paramjit', 'Parwinder', 'Prabhjot', 'Prasanna', 'Rajwinder', 'Rama', 'Ramandeep', 'Raminder',
    'Rupinder', 'Sai', 'Satinder', 'Satwinder', 'Satya', 'Shakti', 'Shashi', 'Simranjeet', 'Simranjit', 'Snehal',
    'Sree', 'Sri', 'Sudipta', 'Sukhdeep', 'Sukhwinder', 'Suman', 'Sunny', 'Surjit', 'Teja', 'Vicky',
]

# Surnames, the same for men and women; they never decide gender
SURNAMES: List[str] = [
    'Achari', 'Acharya', 'Agarwal', 'Ansari', 'Arora', 'Baig', 'Bajwa', 'Bakshi', 'Bandyopadhyay', 'Banerjee',
    'Bansal', 'Bedi', 'Beniwal', 'Bhat', 'Bhatia', 'Bhatt', 'Bhattacharya', 'Biswas', 'Bose', 'Brahmbhatt', 'Brar',
    'Chakraborty', 'Chary', 'Chatterjee', 'Chattopadhyay', 'Chaturvedi', 'Chauhan', 'Chavan', 'Cheema', 'Chishti',
    'Chopra', 'Choudhary', 'Chowdary', 'Chudasama', 'Das', 'Dave', 'Desai', 'Deshmukh', 'Dhillon', 'Dubey', 'Dutta',
    'Farooqui', 'Fernandes', 'Gaikwad', 'Gandhi', 'Ganguly', 'Ghosh', 'Gill', 'Goel', 'Gomes', 'Goud', 'Goyal',
    'Grewal', 'Guha', 'Gupta', 'Hashmi', 'Hegde', 'Iyengar', 'Iyer', 'Jadhav', 'Jafri', 'Jain', 'Jhaveri', 'Jindal',
    'Joshi', 'Kadam', 'Kamat', 'Kamble', 'Kapoor', 'Khan', 'Khanna', 'Khatri', 'Kodali', 'Kohli', 'Krishnan',
    'Kulkarni', 'Kurup', 'Lobo', 'Mahajan', 'Majumdar', 'Malhotra', 'Mann', 'Mansoori', 'Mascarenhas', 'Mazumdar',
    'Mehra', 'Mehta', 'Memon', 'Menon', 'Mirza', 'Mishra', 'Mittal', 'Modi', 'Mondal', 'Mukherjee', 'Mukhopadhyay',
    'Murugan', 'Naidu', 'Nair', 'Nambiar', 'Naqvi', 'Natarajan', 'Nayak', 'Pai', 'Pandey', 'Pandya', 'Panicker',
    'Parekh', 'Parikh', 'Patel', 'Pathak', 'Pathan', 'Patil', 'Pawar', 'Pereira', 'Pillai', 'Pinto', 'Prajapati',
    'Qureshi', 'Raghavan', 'Rajput', 'Randhawa', 'Rao', 'Rathore', 'Rawat', 'Reddy', 'Rizvi', 'Rodrigues',
    'Roychowdhury', 'Saha', 'Sandhu', 'Sarkar', 'Sastry', 'Saxena', 'Selvam', 'Sen', 'Sengupta', 'Sethi', 'Setty',
    'Shah', 'Shaikh', 'Sharma', 'Shastri', 'Sheikh', 'Shenoy', 'Shetty', 'Shinde', 'Shukla', 'Siddiqui', 'Sidhu',
    'Singh', 'Singhal', 'Sodhi', 'Solanki', 'Srivastava', 'Subramanian', 'Sundaram', 'Suri', 'Tandon', 'Thakurta',
    'Tiwari', 'Tripathi', 'Trivedi', 'Upadhyay', 'Usmani', 'Vaghela', 'Varma', 'Venkataraman', 'Verma', 'Virk',
    'Vyas', 'Warrier', 'Yadav', 'Zaidi',
]

# Names sent to Deepgram (speech-to-text) as "key terms" at the start of every English or Hindi call
# (see stt_service.py). Deepgram then hears these names right the first time, instead of English words
# ("Reddy", not "ready"). This is a separate, short list on purpose: Deepgram allows about 500 tokens of
# key terms, and a long list pulls unusual names towards common ones. Add names that keep coming out
# wrong in call transcripts. The full lists above are used by the matcher below.
STT_KEYTERMS: List[str] = [
    # Common in Telangana / Andhra Pradesh
    "Srinivas", "Venkatesh", "Nagaraju", "Srikanth", "Sravan", "Vamsi", "Chaitanya", "Yadagiri", "Mallesh",
    "Lakshmi", "Padma", "Sravani", "Swathi", "Harika", "Mounika", "Keerthi", "Bhargavi", "Pavani", "Lavanya",
    "Sujatha", "Saritha", "Madhavi", "Bhavani", "Jyothi", "Manjula", "Sowmya",
    # Common across India
    "Ravi", "Suresh", "Ramesh", "Mahesh", "Rajesh", "Naveen", "Praveen", "Kiran", "Prasad", "Anil", "Sunil",
    "Vijay", "Harish", "Satish", "Sandeep", "Pradeep", "Karthik", "Murali", "Gopal", "Venu", "Mohan", "Arjun",
    "Rahul", "Rohit", "Amit", "Vikram", "Aditya", "Sai", "Krishna", "Raju",
    "Priya", "Divya", "Kavya", "Anjali", "Kavitha", "Sunitha", "Anitha", "Geetha", "Radha", "Rekha", "Usha",
    "Deepika", "Pooja", "Sneha", "Ramya", "Durga", "Vani",
    # Surnames
    "Reddy", "Rao", "Naidu", "Chowdary", "Goud", "Yadav", "Varma", "Sharma", "Gupta", "Kumar", "Kumari",
    "Devi", "Singh", "Patel", "Murthy", "Achari", "Setty", "Shetty", "Nair", "Iyer", "Babu",
]

# Words callers say around a name ("my name is", "it's for my mother"); never matched as a name on their own
FILLER_WORDS = {
    "a", "actually", "am", "an", "and", "appointment", "are", "booking", "brother", "call", "called", "calling",
    "correct", "dad", "daughter", "doctor", "dr", "father", "for", "full", "he", "her", "hello", "hi", "his", "i",
    "im", "is", "it", "its", "ji", "madam", "mam", "me", "miss", "mom", "mother", "mr", "mrs", "ms", "my",
    "name", "naam", "no", "not", "of", "ok", "okay", "patient", "please", "right", "she", "shri", "sir",
    "sister", "smt", "so", "son", "speaking", "sri", "that", "the", "this", "uh", "um", "wife", "husband",
    "wrong", "yeah", "yes", "hai", "mera", "meri", "uska", "unka", "surname", "last", "first",
}

# Everyday English words a caller may say in the same reply; never treated as a misheard name.
# ("ready" is left out on purpose: it is a common mishearing of Reddy.)
COMMON_WORDS = {
    "about", "after", "again", "ah", "all", "also", "any", "ask", "back", "be", "been", "before", "body", "book",
    "bye", "can", "check", "checkup", "clinic", "cold", "come", "coming", "consultation", "cough", "could", "day",
    "days", "did", "do", "does", "done", "eight", "english", "evening", "excuse", "fever", "fine", "five", "four",
    "from", "general", "get", "give", "go", "going", "good", "got", "had", "has", "have", "head", "help", "here",
    "hindi", "hmm", "hold", "hospital", "how", "just", "know", "like", "make", "mean", "medicine", "mine",
    "mobile", "morning", "much", "myself", "need", "night", "nine", "number", "oh", "one", "only", "other", "our",
    "pain", "phone", "pressure", "problem", "said", "same", "say", "see", "seven", "since", "six", "some", "sorry",
    "speak", "stomach", "sugar", "sure", "take", "talk", "telugu", "tell", "ten", "thank", "thanks", "their",
    "them", "there", "they", "think", "three", "time", "today", "tomorrow", "two", "us", "very", "visit", "wait",
    "want", "was", "we", "week", "weeks", "well", "were", "what", "when", "where", "which", "who", "why", "will",
    "with", "would", "yesterday", "you", "your", "yours", "afternoon", "noon", "evening", "hello", "agent",
}
FILLER_WORDS |= COMMON_WORDS

# Short filler words that speech recognition also makes out of half a name ("lux me" = Lakshmi,
# "sir ish" = Sirish). Only these may be joined with the next or previous word; any other filler word
# ("is", "my", "name") never is, so "is jignesh" is not read as one name.
SOUND_PIECES = {"a", "hi", "he", "her", "me", "sir", "so", "son", "no", "ji", "she", "us", "see", "day", "ten"}

# The agent asked for a name if its last reply has one of these (English, Hindi, Telugu)
NAME_QUESTION_WORDS = ("name", "naam", "नाम", "పేరు")


# ==============================================================================
# 2. MATCHER
# ==============================================================================

class IndianNameMatcher:
    """Indian names indexed by a sound key, loaded once at startup."""

    # Only suggest a name this similar (0..1) to what was heard; lower = more guesses, more wrong ones
    MIN_SCORE = 0.72

    def __init__(self) -> None:
        names = sorted(set(MALE_NAMES + FEMALE_NAMES + UNISEX_NAMES + SURNAMES))
        self.names = names
        self.exact: Dict[str, str] = {name.lower(): name for name in names}
        # lowercase name -> male | female | unisex | surname (which list it is in)
        self.kinds: Dict[str, str] = {}
        lists = (("surname", SURNAMES), ("unisex", UNISEX_NAMES), ("female", FEMALE_NAMES), ("male", MALE_NAMES))
        for kind, group in lists:
            self.kinds.update({name.lower(): kind for name in group})
        # (name, lowercase, sound key), grouped by the key's first letter so a lookup only scans one group
        self._index: Dict[str, List[Tuple[str, str, str]]] = {}
        for name in names:
            key = self.sound_key(name)
            self._index.setdefault(key[:1], []).append((name, name.lower(), key))

    @staticmethod
    def sound_key(word: str) -> str:
        """A consonant "sound key": names that sound alike on a phone line get the same key.

        Groups:  K = k c q g (and kh gh)   T = t d (and th dh)   P = p b f v w (and ph bh)
                 S = s z j (and sh ch zh, and c before e/i/y)    N = n m    x = ks
        Vowels and h are dropped after the first letter; a first vowel becomes "a".
        Examples: Suresh / Shuresh / sir ish -> srs, Lakshmi / lux me -> lksn, Vamsi / bouncy -> pns
        """
        w = re.sub(r"[^a-z]", "", word.lower())
        if not w:
            return ""
        w = w.replace("x", "ks")
        w = re.sub(r"c(?=[eiy])", "s", w)  # "c" sounds like "s" before e, i, y ("bouncy")
        for pair, single in (("ph", "p"), ("bh", "p"), ("kh", "k"), ("gh", "k"), ("ck", "k"), ("qu", "k"),
                             ("th", "t"), ("dh", "t"), ("sh", "s"), ("ch", "s"), ("zh", "s")):
            w = w.replace(pair, single)
        w = w.translate(str.maketrans("cqgdbfvwzjm", "kkktppppssn"))
        first = "a" if w[0] in "aeiouy" else w[0]
        key = [first]
        for ch in w[1:]:
            if ch not in "aeiouyh" and ch != key[-1]:
                key.append(ch)
        return "".join(key)

    def is_known(self, word: str) -> bool:
        return word.lower() in self.exact

    def kind_of(self, name: str) -> Optional[str]:
        """male | female | unisex | surname, or None for a name not in the files."""
        return self.kinds.get(name.strip().lower())

    def match_name(self, heard: str, top_k: int = 3) -> List[Tuple[str, float]]:
        """The names that best match a heard word or phrase, best first: [(name, score 0..1)].

        A phrase is matched as one word ("sir ish" -> "sirish"), because speech recognition often
        splits a name into two English words.
        """
        word = re.sub(r"[^a-z]", "", heard.lower())
        if len(word) < 3:
            return []
        if word in self.exact:
            return [(self.exact[word], 1.0)]
        key = self.sound_key(word)
        scored = []
        for name, lower, name_key in self._index.get(key[:1], []):  # the sound must start the same way
            # Cheap upper bound first: skip names that cannot reach the bar
            if abs(len(name_key) - len(key)) > 3:
                continue
            key_sim = SequenceMatcher(None, key, name_key).ratio()
            if key_sim < 0.6:
                continue
            text_sim = SequenceMatcher(None, word, lower).ratio()
            score = round(0.4 * text_sim + 0.6 * key_sim, 3)
            if score >= self.MIN_SCORE:
                scored.append((name, score))
        scored.sort(key=lambda item: item[1], reverse=True)
        return scored[:top_k]

    def find_misheard_names(self, text: str, gender: Optional[str] = None) -> List[Tuple[str, List[str]]]:
        """Words in the caller's reply that look like a misheard Indian name: [(heard, [likely names])].

        Words that already are a known name are left alone (heard right). Only English letters are
        checked (Hindi or Telugu script is skipped). gender (male | female), when the patient's gender is
        already known from the call (e.g. "my daughter"), puts names of that gender first and drops names of
        the other gender if any other name fits.
        """
        tokens = re.findall(r"[a-z']+", text.lower().replace("’", "'"))
        tokens = [t.replace("'", "") for t in tokens]
        # Every one- and two-word span ("lux me" as well as "lux"), scored; the best spans win
        options = []
        for size in (1, 2):
            for start in range(len(tokens) - size + 1):
                words = tokens[start:start + size]
                # Skip what is only filler, joins a word with a filler word that is never part of a name
                # ("is jignesh"), or contains a name that was heard right
                if all(w in FILLER_WORDS for w in words) or any(self.is_known(w) for w in words):
                    continue
                if size > 1 and any(w in FILLER_WORDS and w not in SOUND_PIECES for w in words):
                    continue
                matches = self.match_name("".join(words), top_k=6)
                if gender in ("male", "female"):
                    fitting = [m for m in matches if self.kind_of(m[0]) != ("female" if gender == "male" else "male")]
                    matches = fitting or matches
                if matches:
                    options.append((matches[0][1], start, size, " ".join(words), [n for n, _ in matches[:3]]))
        found: List[Tuple[int, str, List[str]]] = []
        used = set()
        for _, start, size, heard, names in sorted(options, key=lambda o: o[0], reverse=True):
            span = set(range(start, start + size))
            if span & used:
                continue
            used |= span
            found.append((start, heard, names))
        return [(heard, names) for _, heard, names in sorted(found)[:2]]

    def build_llm_name_hint(self, text: str, gender: Optional[str] = None) -> Optional[str]:
        """A private note for the agent when the caller's reply may hold a misheard Indian name, else None."""
        found = self.find_misheard_names(text, gender)
        if not found:
            return None
        guesses = "; ".join(f"\"{heard}\" may be {' or '.join(names)}" for heard, names in found)
        return (
            f"NAME CHECK (from the system, not the caller): speech recognition may have misheard the name in the "
            f"caller's last reply. {guesses}. If one of these fits, use it, then check it with the caller as usual "
            f"(\"Just to confirm, the patient's name is ..., is that correct?\"). Never ask them to spell it."
        )


FIRST_NAME_KINDS = ("male", "female", "unisex")

# The patient usually has the caller's surname (or father's/husband's initial) for these relations.
# In-laws, sisters (often married into another family), friends and others are left alone.
SURNAME_SHARING_RELATIONS = {
    "mother", "father", "wife", "husband", "daughter", "son", "brother",
    "grandfather", "grandmother", "grandson", "granddaughter",
}


def _spelling_key(word: str) -> str:
    """The word with spelling-only differences removed (h, doubled letters, w/v, ee/i, oo/u, a final y)."""
    w = word.lower().replace("w", "v").replace("ee", "i").replace("oo", "u")
    w = re.sub(r"y$", "i", w).replace("h", "")
    return re.sub(r"(.)\1+", r"\1", w)


def normalize_name(heard: str) -> str:
    """The name to save, from the name the caller confirmed, each word looked up in all the lists:

    - a known name (any list) gets its usual spelling: "sreeja reddy" -> "Sreeja Reddy"
    - the first word, if not known, may be the same first name spelled differently: "Sreejaa" -> "Sreeja".
      Only spelling counts: a different name that merely sounds close is kept as said ("Bhavin", not "Bhavan")
    - a surname (or any later word) that is not in the lists is kept exactly as said: "kodali" -> "Kodali"
    - a single letter is kept as an initial: "sreeja k" -> "Sreeja K"
    """
    words = re.findall(r"[A-Za-z]+", heard or "")
    if not words:
        return (heard or "").strip()
    out = []
    for i, word in enumerate(words):
        lower = word.lower()
        if len(word) == 1:
            out.append(word.upper())
        elif lower in name_matcher.exact:
            out.append(name_matcher.exact[lower])
        else:
            close = None
            if i == 0:
                close = next((n for n, score in name_matcher.match_name(word, top_k=3)
                              if score >= 0.9 and name_matcher.kind_of(n) in FIRST_NAME_KINDS
                              and _spelling_key(n) == _spelling_key(word)), None)
            out.append(close or word[:1].upper() + word[1:].lower())
    return " ".join(out)


def family_surname(patient_name: str, caller_name: Optional[str], relation: Optional[str]) -> Optional[str]:
    """The surname (or initial) to add when a family member was booked with a first name only, else None.

    "Sreeja", caller "Ramesh Reddy", daughter -> "Reddy"   (the caller's surname)
    "Sreeja", caller "Ramesh Kodali", daughter -> "Kodali" (a surname not in the lists, as said)
    "Sreeja", caller "Ramesh" or "K Ramesh", daughter -> "R" (no surname: the caller's first-name initial)
    "Sreeja", any caller, friend -> None.  "Sreeja Reddy" (already has one) -> None.
    """
    if relation not in SURNAME_SHARING_RELATIONS or not caller_name or len(patient_name.split()) != 1:
        return None
    words = normalize_name(caller_name).split()
    given = next((w for w in words if len(w) > 1), None)
    if given is None:
        return None
    later = [w for w in words[words.index(given) + 1:] if len(w) > 1]
    surname = next((w for w in reversed(later) if name_matcher.kind_of(w) == "surname"), None)
    if surname is None:
        surname = next((w for w in reversed(later) if name_matcher.kind_of(w) not in FIRST_NAME_KINDS), None)
    return surname or given[0]


def asked_for_name(agent_reply: str) -> bool:
    """True if the agent's reply asked for (or checked) a name."""
    reply = agent_reply.lower()
    return any(word in reply for word in NAME_QUESTION_WORDS)


# Loaded once when the backend starts
name_matcher = IndianNameMatcher()
