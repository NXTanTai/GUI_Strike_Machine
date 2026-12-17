from tensorflow.keras import layers, Model

inp = layers.Input(shape=(20, 14))                       # 20 bước × 14 đặc trưng
x = layers.Conv1D(64, 5, padding="same", activation="relu")(inp)
x = layers.MaxPooling1D(2)(x)                            # 10 × 64
x = layers.Conv1D(128, 3, padding="same", activation="relu")(x)
x = layers.MaxPooling1D(2)(x)                            # 5 × 128
x = layers.LSTM(128, return_sequences=True, dropout=0.2)(x)
x = layers.GlobalMaxPooling1D()(x)                       # 128
x = layers.Dropout(0.3)(layers.Dense(128, activation="relu")(x))
x = layers.Dropout(0.2)(layers.Dense(64, activation="relu")(x))

fault  = layers.Dense(4, activation="softmax", name="fault_type")(x)   # None/SG/SS/OC
string = layers.Dense(3, activation="softmax", name="string")(x)       # None/S1/S2
module = layers.Dense(6, activation="softmax", name="module")(x)       # M1–M6

model = Model(inp, [fault, string, module])
model.compile(optimizer="adam",
              loss="sparse_categorical_crossentropy",
              metrics=["accuracy"])
model.summary()